#!/usr/bin/env python3
"""HTTP-песочница для DGX Chat.

  POST /run          {"code": "..."}                -> результат выполнения Python
  POST /pdf/extract  {"pdf_base64": "..."}          -> {"pages", "text", "truncated"}
  POST /pdf/create   {"title": "...", "content": ""} -> {"pdf_base64", "pages"}
  POST /fetch        {"url": "https://..."}         -> {"url", "title", "text", "truncated", "images"} (страница как текст)
  POST /image        {"url": "https://..."}         -> {"url", "name", "mime", "width", "height", "b64", "vision_b64"} (картинка)
  GET  /health

/files/<sha256> (PUT, тело — байты файла, можно со сжатием Content-Encoding: deflate) кладёт файл в кэш по хешу;
/run принимает {"files": [{"name", "sha256", "size"}]} (файлы из кэша; нет в кэше — 412 со списком недостающих хешей)
или прежний вид {"files": [{"name", "b64"}]} (файлы кладутся в рабочий каталог контейнера) и возвращает
{"files": [{"name", "size", "b64"}], "files_skipped": [...]} — новые и изменённые кодом файлы.

Всё исполняется в одноразовом Docker-контейнере: без сети, с лимитами памяти/CPU/процессов,
read-only корнем и маленьким tmpfs. Разбор и создание PDF — тоже в контейнере (без сети всегда).
Флаг --allow-network (по умолчанию выключен) даёт ТОЛЬКО /run исходящий интернет через отдельную
docker-сеть, LAN и localhost для которой закрывает setup_network.sh. Флаг --network-on-request даёт сеть
только запросам с {"network": true} (приложение посылает его после согласия пользователя), остальным — нет.
/fetch скачивает страницу в контейнере с сетью (--allow-network или --network-on-request: нужна та же сеть
--network-name, где LAN и localhost закрыты); без этих флагов отвечает 503.
Режим --unsafe-local выполняет всё без Docker и БЕЗ изоляции — только для отладки.

Сервер слушает только то, что указано в --host (по умолчанию 127.0.0.1); публикуется через Caddy
с проверкой Bearer-ключа (см. docs/CODE_SANDBOX.md).

Авторизация самого сервера: --token-file (или переменная DGX_SANDBOX_TOKEN) включает проверку
«Authorization: Bearer <токен>» на всех путях. Для любого --host, кроме loopback, токен обязателен:
иначе любой узел сети или VPN выполнял бы код без ключа. Caddy подставляет этот токен сам.
"""
import argparse
import base64
import binascii
import collections
import contextlib
import copy
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # shared_chats.py лежит рядом (в том числе при импорте из тестов)
import audio_asr  # noqa: E402
import browser_request  # noqa: E402
import orch_tools  # noqa: E402
import orchestrator  # noqa: E402
import shared_chats  # noqa: E402
import image_service  # noqa: E402
import dgx_status  # noqa: E402
import pip_environments  # noqa: E402

MAX_CODE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 16 * 1024
# Сколько байт вывода одного потока читаем вообще: дальше процесс считается «убегающим» и убивается.
# Память хоста держит только первые MAX_OUTPUT_BYTES, остальное читается и выбрасывается.
MAX_STREAM_BYTES = 2 * 1024 * 1024
READ_CHUNK = 64 * 1024
MAX_PDF_BYTES = 16 * 1024 * 1024
MAX_PDF_TEXT_BYTES = 256 * 1024
# чтение PDF с распознаванием сканов: воркер сам ограничивает OCR бюджетом 45 с, маршрут Caddy ждёт 65 с
PDF_EXTRACT_TIMEOUT = 55.0
MAX_PDF_RESULT_BYTES = 24 * 1024 * 1024
MAX_CONTENT_BYTES = 200 * 1024
PDF_TIMEOUT = 30.0
WORKER_DIR = Path(__file__).resolve().parent / "worker"
IMAGE_WORKER_DIR = "/opt/sandbox"
# Файлы пользователя для кода: до 64 файлов, каждый до 100 МиБ, суммарно до 200 МиБ на запуск (через кэш по sha256 они
# не едут в каждом запросе); в ответ — до 8 файлов и 100 МиБ
MAX_INPUT_FILES = orch_tools.MAX_WORKSPACE_FILES
# Модель может попросить больше времени на запуск (поле timeout запроса /run), но не больше этого предела
MAX_RUN_TIMEOUT = 180.0
HOST_BASH_HELPER = "/usr/local/lib/dgx-sandbox/host_bash.py"
# Репозитории пользователя (--repos-dir) монтируются в /repos только на чтение. Окружение git для каталога, владелец которого не
# совпадает с пользователем контейнера: без глобального конфига, без блокировок индекса (каталог только для чтения), без пейджера и
# вопросов в терминале. Настройки safe.directory=* и core.hooksPath=/dev/null лежат в /etc/gitconfig образа (не в переменных
# окружения: при локальном клонировании git очищает их у дочернего процесса и safe.directory терялась бы)
GIT_ENV = ["-e", "GIT_CONFIG_GLOBAL=/dev/null", "-e", "GIT_TERMINAL_PROMPT=0", "-e", "GIT_PAGER=cat",
           "-e", "GIT_OPTIONAL_LOCKS=0"]
MAX_INPUT_BYTES = shared_chats.MAX_FILE_BYTES
MAX_INPUT_TOTAL_BYTES = orch_tools.MAX_WORKSPACE_BYTES
MAX_OUTPUT_FILES = 8
MAX_OUTPUT_FILE_BYTES = shared_chats.MAX_FILE_BYTES
MAX_OUTPUT_TOTAL_BYTES = 100 * 1024 * 1024
MAX_FILE_NAME = 200
MAX_WALK_FILES = 300
# Файлы выходят хвостом stdout (после маркера): хвост хранится отдельно, а в счёт «убегающего» вывода не идёт
# Служебные файлы кода (имя начинается с «_», например _helpers.py, _cache_data.pkl, и всё внутри папок «_…», например _tiles/)
# остаются на сервере в сессии диалога и подкладываются коду в следующих запусках, но клиенту не возвращаются
MAX_SERVICE_TOTAL_BYTES = 32 * 1024 * 1024
# служебных файлов в сессии: корневые «_…» и всё внутри папок «_…» (кэш тайлов, пакеты, промежуточные данные)
MAX_SERVICE_FILES = 400
MAX_SERVICE_WALK = 20000
SESSION_TTL_S = 7 * 24 * 3600
# Сколько запрос ждёт, пока закончится предыдущий запуск той же сессии (например, брошенный клиентом после «Стоп»);
# дольше ждать нельзя: ожидание плюс выполнение должны уложиться в таймаут клиента
SESSION_WAIT_S = 10.0
SESSION_MAX_BYTES = 2 * 1024 * 1024 * 1024
# ключ сессии: «<id>-<время создания>» у локального диалога и «s<id>-<время создания>» у общего чата на DGX
SESSION_KEY_RE = re.compile(r"^s?[0-9]{1,18}-[0-9]{1,12}$")
# общие чаты: сообщение с картинками и документом в base64 может быть большим; файл чата — как файл песочницы
MAX_SHARED_BODY = 96 * 1024 * 1024
MAX_SHARED_FILE_BODY = shared_chats.MAX_FILE_BYTES + 4096
FILES_TAIL_BYTES = (MAX_OUTPUT_TOTAL_BYTES + MAX_SERVICE_TOTAL_BYTES) * 4 // 3 + 512 * 1024
MAX_RUN_BODY = MAX_INPUT_TOTAL_BYTES * 4 // 3 + MAX_CODE_BYTES * 6 + 512 * 1024
MAX_EXEC_BODY = MAX_RUN_BODY + (MAX_SERVICE_TOTAL_BYTES + shared_chats.MAX_PACKAGE_BYTES) * 4 // 3 + 1024 * 1024
FETCH_TIMEOUT = 25.0
MAX_FETCH_RESULT_BYTES = 256 * 1024
# Кэш файлов по sha256: файл диалога приходит на сервер один раз, дальше запуски ссылаются на хеш
CACHE_MAX_BYTES = 4 * 1024 * 1024 * 1024
CACHE_TTL_S = 7 * 24 * 3600
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMPRESS_MIN_BYTES = 8 * 1024
MAX_IMAGE_RESULT_BYTES = 12 * 1024 * 1024
IMAGE_TIMEOUT = 35.0
# Снимок страницы: Chromium (до 40 с на загрузку) плюс запуск контейнера; браузеру нужно больше процессов и памяти
SHOT_TIMEOUT = 55.0
SHOT_PIDS = 512
SHOT_MEMORY = "2g"
MAX_SHOT_PART = 4
MAX_URL_LENGTH = 2000

# Запускается внутри контейнера как `python -I -c BOOT`: кладёт файлы пользователя в рабочий каталог, выполняет код
# отдельным процессом (stdout/stderr идут как раньше) и в конце печатает маркер с новыми/изменёнными файлами.
BOOT = r"""
import base64, json, os, stat, subprocess, sys
req = json.loads(sys.stdin.buffer.read().decode("utf-8"))
root = os.getcwd()
before = {}
for item in req.get("files") or []:
    rel = "/".join(p for p in item["name"].replace("\\", "/").split("/") if p not in ("", ".", ".."))
    if not rel:
        continue
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(base64.b64decode(item["b64"]))
    info = os.stat(path)
    before[rel] = (info.st_size, info.st_mtime_ns)
# -I не кладёт рабочий каталог в sys.path: добавляем его в конец (стандартные модули главнее), чтобы работал import _helpers
runner = ("import sys, os, __main__\n"
          "if os.path.isdir('/work/_site'):\n    sys.path.insert(0, '/work/_site')\n"
          "sys.path.append(os.getcwd())\n"
          "exec(compile(sys.stdin.read(), '<stdin>', 'exec'), __main__.__dict__)\n")
tmpdir = os.path.join(root, ".tmp")
os.makedirs(tmpdir, exist_ok=True)
if req.get("shell"):
    # run_bash: команда для bash в том же контейнере и рабочем каталоге; stdin закрыт, чтобы команды не ждали ввода
    # корень контейнера только для чтения, а patch, mktemp, ffmpeg пишут во временные файлы: TMPDIR — скрытая папка рабочего
    # каталога (скрытые папки в результат не попадают)
    proc = subprocess.run(["bash", "-c", req["code"]], stdin=subprocess.DEVNULL, env=dict(os.environ, TMPDIR=tmpdir))
else:
    proc = subprocess.run([sys.executable, "-I", "-c", runner], input=req["code"].encode("utf-8"),
                          env=dict(os.environ, TMPDIR=tmpdir))
code = proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
found, skipped, total, seen = [], [], 0, 0
# Служебные файлы (корень с «_» в имени и всё внутри папок «_…») разбираем отдельно от ограниченного обхода: список present
# должен быть полным, иначе сервер счёл бы «пропавшими» файлы, до которых обход не дошёл. Лимит считается по всему набору.
svc = []
walked = 0
for name in sorted(os.listdir(root)):
    if not name.startswith("_") or name in ("__pycache__", "_site"):
        continue
    top = os.path.join(root, name)
    try:
        info = os.lstat(top)
    except OSError:
        continue
    if stat.S_ISREG(info.st_mode):
        svc.append((name, info))
    elif stat.S_ISDIR(info.st_mode) and req.get("session"):
        # без сессии папка «_…» — обычная папка: её файлы идут пользователю общим обходом
        for folder, dirs, names in os.walk(top):
            # Внутри служебного корня сохраняем и скрытые данные; корневая .tmp остаётся временной.
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for item in sorted(names):
                walked += 1
                if walked > %(svcwalk)d:
                    break
                path = os.path.join(folder, item)
                try:
                    sub = os.lstat(path)
                except OSError:
                    continue
                if stat.S_ISREG(sub.st_mode):
                    svc.append((os.path.relpath(path, root).replace(os.sep, "/"), sub))
present = [name for name, info in svc]
service_total = sum(info.st_size for name, info in svc if before.get(name) == (info.st_size, info.st_mtime_ns))
svc_found = []
for name, info in svc:
    if before.get(name) == (info.st_size, info.st_mtime_ns):
        continue
    if info.st_size > %(file)d or service_total + info.st_size > %(service)d or len(svc_found) >= %(svcfiles)d:
        skipped.append({"name": name, "size": info.st_size})
        continue
    service_total += info.st_size
    with open(os.path.join(root, name), "rb") as handle:
        data = handle.read()
    svc_found.append({"name": name, "size": len(data), "b64": base64.b64encode(data).decode("ascii")})
found = list(svc_found)
for folder, dirs, names in os.walk(root):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__" and not (folder == root and d == "_site")
                     and not (req.get("session") and folder == root and d.startswith("_")))
    for name in sorted(names):
        if name.startswith("."):
            continue
        seen += 1
        if seen > %(walk)d:
            break
        path = os.path.join(folder, name)
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        if "/" not in rel and rel.startswith("_"):
            continue  # служебный файл корня: разобран выше
        if before.get(rel) == (info.st_size, info.st_mtime_ns):
            continue
        if info.st_size > %(file)d or total + info.st_size > %(total)d or len(found) - len(svc_found) >= %(count)d:
            skipped.append({"name": rel, "size": info.st_size})
            continue
        with open(path, "rb") as handle:
            data = handle.read()
        total += len(data)
        found.append({"name": rel, "size": len(data), "b64": base64.b64encode(data).decode("ascii")})
sys.stdout.flush()
block = "\n@@DGX-FILES:" + req["nonce"] + "@@\n" + json.dumps({"files": found, "skipped": skipped, "present": present}) + "\n"
sys.stdout.buffer.write(block.encode("utf-8"))
sys.stdout.buffer.flush()
sys.exit(code)
""" % {"walk": MAX_WALK_FILES, "file": MAX_OUTPUT_FILE_BYTES, "total": MAX_OUTPUT_TOTAL_BYTES,
       "count": MAX_OUTPUT_FILES, "service": MAX_SERVICE_TOTAL_BYTES, "svcfiles": MAX_SERVICE_FILES,
       "svcwalk": MAX_SERVICE_WALK}


def clip(data: bytes, seen: int = -1, overflow: bool = False) -> str:
    """data — сохранённое начало вывода (не больше MAX_OUTPUT_BYTES), seen — сколько байт программа вывела всего."""
    total = len(data) if seen < 0 else seen
    text = data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
    if overflow:
        text += "\n...[вывод обрезан, выполнение прервано: превышен лимит вывода]"
    elif total > MAX_OUTPUT_BYTES:
        text += f"\n...[вывод обрезан, всего {total} байт]"
    return text


ExecResult = collections.namedtuple(
    "ExecResult", "out err timed_out returncode started seen_out seen_err overflow tail")


def safe_file_name(name):
    """Относительный путь без «..», «.», пустых частей и обратных слэшей; пустая строка — имя непригодно."""
    if not isinstance(name, str) or "\0" in name:
        return ""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return "/".join(parts)[:MAX_FILE_NAME]


def is_service_name(name):
    """Служебный файл кода: корень с именем «_…» или внутри папки «_…» (путь без «..»)."""
    return (isinstance(name, str) and safe_file_name(name) == name and name.startswith("_")
            and not name.endswith(".part") and "__pycache__" not in name.split("/"))


class SessionStore:
    """Служебные файлы кода по сессиям диалогов: каталог на сессию; файлы корня «_…» и всё внутри папок «_…».

    Живут между запусками, клиенту не отдаются. Лишнее убирается по давности: старше SESSION_TTL_S и сверх лимита."""

    def __init__(self, directory, max_bytes=SESSION_MAX_BYTES, ttl=SESSION_TTL_S):
        self.directory = Path(directory)
        self.max_bytes = max_bytes
        self.ttl = ttl
        self.lock = threading.Lock()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.evict()

    def _dir(self, key):
        return self.directory / key

    def load(self, key):
        """Файлы сессии для подкладывания в рабочий каталог: [{name, b64}]."""
        result, folder = [], self._dir(key)
        with self.lock:
            if not folder.is_dir():
                return result
            for entry in sorted(folder.rglob("*")):
                if entry.is_symlink() or not entry.is_file():
                    continue
                rel = entry.relative_to(folder).as_posix()
                if is_service_name(rel):
                    try:
                        result.append({"name": rel, "b64": base64.b64encode(entry.read_bytes()).decode("ascii")})
                    except OSError:
                        continue
            try:
                os.utime(folder)  # обращение продлевает жизнь сессии
            except OSError:
                pass
        return result

    def apply(self, key, changed, present):
        """changed — [{name, b64}] изменённые за запуск служебные файлы; present — имена, что остались в каталоге.
        Файлы сессии, которых больше нет в present, удаляются (код их удалил)."""
        folder = self._dir(key)
        with self.lock:
            folder.mkdir(parents=True, exist_ok=True)
            keep = set(present or []) | {c["name"] for c in changed}
            for entry in folder.rglob("*"):
                if entry.is_file() and not entry.name.endswith(".part") and entry.relative_to(folder).as_posix() not in keep:
                    entry.unlink(missing_ok=True)
            # опустевшие папки убираем, глубокие первыми
            for entry in sorted((e for e in folder.rglob("*") if e.is_dir()), key=lambda e: len(e.parts), reverse=True):
                try:
                    entry.rmdir()
                except OSError:
                    pass
            for item in changed:
                name = item["name"]
                if not is_service_name(name):
                    continue
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + "." + uuid.uuid4().hex[:8] + ".part")
                tmp.write_bytes(base64.b64decode(item["b64"]))
                os.replace(tmp, target)
            try:
                os.utime(folder)
            except OSError:
                pass
        self.evict()

    def evict(self):
        with self.lock:
            now = time.time()
            sessions = []
            for folder in self.directory.iterdir():
                if not folder.is_dir():
                    continue
                size = 0
                for entry in folder.rglob("*"):
                    try:
                        info = entry.stat()
                    except OSError:
                        continue
                    if entry.is_dir():
                        continue
                    if entry.name.endswith(".part") and now - info.st_mtime > 3600:
                        entry.unlink(missing_ok=True)
                        continue
                    size += info.st_size
                try:
                    mtime = folder.stat().st_mtime
                except OSError:
                    continue
                sessions.append((mtime, size, folder))
            sessions.sort(key=lambda f: f[0])
            total = sum(f[1] for f in sessions)
            for mtime, size, folder in sessions:
                if now - mtime > self.ttl or total > self.max_bytes:
                    shutil.rmtree(folder, ignore_errors=True)
                    total -= size


class FileCache:
    """Файлы по sha256 на диске. Лишнее убирается по давности (mtime): старше CACHE_TTL_S и сверх лимита размера."""

    def __init__(self, directory, max_bytes=CACHE_MAX_BYTES, ttl=CACHE_TTL_S):
        self.directory = Path(directory)
        self.max_bytes = max_bytes
        self.ttl = ttl
        self.lock = threading.Lock()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.evict()

    def path(self, sha):
        return self.directory / sha

    def has(self, sha, size=None):
        try:
            info = self.path(sha).stat()
        except OSError:
            return False
        return size is None or info.st_size == size

    def ensure(self, sha, size):
        """Файл есть в кэше или найден в запасном источнике (хранилище общих чатов) и скопирован в кэш."""
        if self.has(sha, size):
            return True
        fallback = getattr(self, "fallback", None)
        data = fallback(sha, size) if fallback else None
        if data is None:
            return False
        self.store(sha, data)
        return True

    def read(self, sha):
        path = self.path(sha)
        data = path.read_bytes()
        try:
            os.utime(path)  # обращение продлевает жизнь файла
        except OSError:
            pass
        return data

    def store(self, sha, data):
        with self.lock:
            tmp = self.directory / (sha + "." + uuid.uuid4().hex[:8] + ".part")
            tmp.write_bytes(data)
            os.replace(tmp, self.path(sha))
        self.evict()

    def evict(self):
        with self.lock:
            now = time.time()
            files = []
            for entry in self.directory.iterdir():
                try:
                    info = entry.stat()
                except OSError:
                    continue
                if entry.name.endswith(".part") and now - info.st_mtime > 3600:
                    entry.unlink(missing_ok=True)
                elif SHA256_RE.match(entry.name):
                    files.append((info.st_mtime, info.st_size, entry))
            files.sort(key=lambda f: f[0])
            total = sum(f[1] for f in files)
            for mtime, size, entry in files:
                if now - mtime > self.ttl or total > self.max_bytes:
                    entry.unlink(missing_ok=True)
                    total -= size


def parse_input_files(raw, cache=None):
    """Проверяет файлы запроса. Возвращает (список {name, b64}, None) или (None, (статус, сообщение[, дополнение])).

    Элемент — {name, b64} (файл в теле) или {name, sha256, size} (файл из кэша). Если из кэша чего-то нет, ответ 412
    со списком недостающих хешей: приложение загрузит их через PUT /files/<sha256> и повторит запрос."""
    if raw is None:
        return [], None
    if not isinstance(raw, list) or len(raw) > MAX_INPUT_FILES:
        return None, (413, "too many files")
    result, total, missing = {}, 0, []
    for item in raw:
        if not isinstance(item, dict):
            return None, (400, "bad file")
        name = safe_file_name(item.get("name"))
        if not name:
            return None, (400, "bad file name")
        if isinstance(item.get("b64"), str):
            try:
                size = len(base64.b64decode(item["b64"], validate=True))
            except (binascii.Error, ValueError):
                return None, (400, "bad base64")
            payload = item["b64"]
        else:
            sha, size = item.get("sha256"), item.get("size")
            if (cache is None or not isinstance(sha, str) or not SHA256_RE.match(sha)
                    or not isinstance(size, int) or isinstance(size, bool) or size < 0 or size > MAX_INPUT_BYTES):
                return None, (400, "bad file")
            payload = None
            if not cache.ensure(sha, size):
                if sha not in missing:
                    missing.append(sha)
        total += size
        if size > MAX_INPUT_BYTES or total > MAX_INPUT_TOTAL_BYTES:
            return None, (413, "files too large")
        result[name] = {"name": name, "b64": payload, "sha": None if payload is not None else item["sha256"]}
    if missing:
        return None, (412, "missing files", {"missing": missing})
    files = []
    for entry in result.values():
        if entry["b64"] is None:
            try:
                entry["b64"] = base64.b64encode(cache.read(entry["sha"])).decode("ascii")
            except OSError:
                return None, (412, "missing files", {"missing": [entry["sha"]]})
        files.append({"name": entry["name"], "b64": entry["b64"]})
    return files, None


def classify(exit_code: int, timed_out: bool, overflow: bool = False) -> str:
    """ok | runtime_error | timeout | resource_limit (137 = SIGKILL, обычно OOM-killer)."""
    if timed_out:
        return "timeout"
    if overflow:
        return "resource_limit"
    if exit_code == 0:
        return "ok"
    if exit_code == 137:
        return "resource_limit"
    return "runtime_error"


class Runner:
    def __init__(self, args, parent=None):
        self.args = args
        self.slots = parent.slots if parent else threading.BoundedSemaphore(args.concurrency)
        self.cache = FileCache(os.path.expanduser(args.cache_dir), int(args.cache_max_gb * 1024 ** 3))
        self.pip = pip_environments.PipEnvironments(
            os.path.expanduser(args.cache_dir).rstrip("/\\") + "-python", getattr(args, "image", "dgx-sandbox:latest"), self._exec,
            enabled=bool(getattr(args, "allow_pip", False)))
        # служебные файлы кода по диалогам лежат рядом с кэшем: <cache-dir>-sessions
        self.sessions = SessionStore(os.path.expanduser(args.cache_dir).rstrip("/\\") + "-sessions")
        # общие чаты (вкладка «Общие» приложения): по умолчанию рядом с кэшем, в серверном режиме — --shared-dir
        shared_dir = getattr(args, "shared_dir", "") or (os.path.expanduser(args.cache_dir).rstrip("/\\") + "-shared")
        self.account = getattr(args, "account", "")
        self.shared = shared_chats.SharedStore(os.path.expanduser(shared_dir))
        self.shared_api = shared_chats.SharedApi(self.shared)
        sd_url = getattr(args, "sd_url", "")
        image_container = getattr(args, "image_container", "")
        self.image_service = parent.image_service if parent else None
        if parent is None and image_container and sd_url:
            self.image_service = image_service.ImageService(
                image_container, orchestrator.Upstream(sd_url),
                state_file=Path(os.path.expanduser(shared_dir)) / "image-service.json",
                switch_script=getattr(args, "image_switch_script", None))
        asr_url = getattr(args, "asr_url", "")
        self.transcriber = parent.transcriber if parent else None
        if asr_url and parent is None:
            asr_key_file = getattr(args, "asr_key_file", "")
            key = Path(asr_key_file).expanduser().read_text(encoding="utf-8").strip() if asr_key_file else ""
            self.transcriber = audio_asr.Transcriber(asr_url, args.asr_container, args.asr_idle, args.asr_min_gib, key)
            if self.image_service and args.image_min_gib:
                self.image_service.before_start = self._image_memory_check
        self.asr_jobs = audio_asr.Jobs(self.transcriber) if self.transcriber else None
        # оркестратор ответов (цикл «вопрос → модель → инструменты» на сервере): нужен адрес сервера модели
        self.orch = None
        self.orch_api = None
        llm_url = getattr(args, "llm_url", "")
        if llm_url:
            key = ""
            key_file = getattr(args, "llm_key_file", "")
            if key_file:
                with open(os.path.expanduser(key_file), encoding="utf-8") as handle:
                    key = handle.read().strip()
            prompt = ""
            prompt_file = getattr(args, "system_prompt_file", "")
            if prompt_file and os.path.isfile(os.path.expanduser(prompt_file)):
                with open(os.path.expanduser(prompt_file), encoding="utf-8") as handle:
                    prompt = handle.read().strip()
            searx_url = getattr(args, "searx_url", "")
            searx = orch_tools.Searx(orchestrator.Upstream(searx_url)) if searx_url else None
            toolbox = orch_tools.ToolBox(self.shared, RunnerBackend(self), searx)
            self.orch = orchestrator.Orchestrator(self.shared, llm_url, sd_url, key, prompt, toolbox=toolbox,
                                                  image_service=self.image_service, status_provider=dgx_status.collect,
                                                  transcriber=self.transcriber, account=self.account)
            self.orch_api = orchestrator.OrchApi(self.orch)
        self.cache.fallback = self.shared.blob_bytes  # /run со ссылкой на файл общего чата берёт его прямо из хранилища
        self._session_locks = {}
        self._session_guard = threading.Lock()

    def _image_memory_check(self):
        threshold = self.args.image_min_gib * 1024 ** 2
        if audio_asr.available_memory_kib() < threshold:
            self.transcriber.stop_idle()
            if audio_asr.available_memory_kib() < threshold:
                raise shared_chats.ApiError(503, "Недостаточно памяти для запуска сервера изображений")

    # ---- низкий уровень -------------------------------------------------------------------
    def _exec(self, cmd, stdin: bytes, timeout, on_timeout=None, cwd=None,
              keep_out=MAX_OUTPUT_BYTES, keep_err=MAX_OUTPUT_BYTES, kill_after=MAX_STREAM_BYTES,
              tail_keep=0, marker=b""):
        """Запускает процесс и читает stdout/stderr параллельно порциями.

        В памяти остаётся не больше keep_out/keep_err байт, остальное читается и выбрасывается (иначе
        communicate() копил бы весь вывод в процессе сервера, а лимит памяти контейнера буфер хоста не ограничивает).
        Если один из потоков превысил kill_after байт, процесс (и контейнер) убивается: overflow=True.
        tail_keep > 0 — отдельно хранить последние байты stdout (там блок файлов после маркера);
        marker — после его появления в stdout порог вывода растёт на tail_keep (блок файлов не считается «потоком»).
        """
        started = time.monotonic()
        tree = cwd is not None  # только --unsafe-local передаёт cwd
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd,
                                start_new_session=tree and os.name != "nt")
        kill_lock = threading.Lock()
        killed = []

        def terminate():
            with kill_lock:
                if killed:
                    return
                killed.append(True)
            if on_timeout:
                on_timeout()
            if tree:
                # без Docker код выполняет дочерний процесс загрузчика: убиваем всё дерево, иначе он держит каналы
                try:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=15)
                    else:
                        import signal
                        os.killpg(proc.pid, signal.SIGKILL)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            try:
                proc.kill()
            except OSError:
                pass

        sinks = {"out": {"chunks": [], "kept": 0, "seen": 0, "over": False,
                         "tail": collections.deque(), "tail_len": 0, "last": b"", "marked": False},
                 "err": {"chunks": [], "kept": 0, "seen": 0, "over": False,
                         "tail": collections.deque(), "tail_len": 0, "last": b"", "marked": False}}

        def pump(stream, keep, sink, tail, limit, marker):
            while True:
                data = stream.read1(READ_CHUNK)
                if not data:
                    stream.close()
                    break
                sink["seen"] += len(data)
                if sink["kept"] < keep:
                    part = data[:keep - sink["kept"]]
                    sink["chunks"].append(part)
                    sink["kept"] += len(part)
                if tail:
                    sink["tail"].append(data)
                    sink["tail_len"] += len(data)
                    while sink["tail_len"] - len(sink["tail"][0]) >= tail:
                        sink["tail_len"] -= len(sink["tail"].popleft())
                if marker and not sink["marked"]:
                    window = sink["last"] + data
                    sink["marked"] = marker in window
                    sink["last"] = window[-len(marker):]
                if sink["seen"] > limit + (tail if sink["marked"] else 0) and not sink["over"]:
                    sink["over"] = True
                    # Убиваем из отдельного потока, а сами продолжаем вычитывать и выбрасывать вывод: пока поток
                    # не вычитан, Docker не может остановить контейнер (docker kill в этом потоке повис бы).
                    threading.Thread(target=terminate, daemon=True).start()

        def feed():
            try:
                proc.stdin.write(stdin)
            except (BrokenPipeError, OSError, ValueError):
                pass  # процесс закончил или упал, не дочитав ввод
            finally:
                try:
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

        threads = [
            threading.Thread(target=pump, args=(proc.stdout, keep_out, sinks["out"], tail_keep, kill_after, marker),
                             daemon=True),
            threading.Thread(target=pump, args=(proc.stderr, keep_err, sinks["err"], 0, kill_after, b""),
                             daemon=True),
            threading.Thread(target=feed, daemon=True),
        ]
        for t in threads:
            t.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate()
            proc.wait()
        # после завершения (или kill) каналы закрываются, читатели заканчивают сами
        for t in threads:
            t.join(timeout=10)
        overflow = sinks["out"]["over"] or sinks["err"]["over"]
        return ExecResult(b"".join(sinks["out"]["chunks"]), b"".join(sinks["err"]["chunks"]), timed_out,
                          proc.returncode, started, sinks["out"]["seen"], sinks["err"]["seen"], overflow,
                          b"".join(sinks["out"]["tail"]))

    def _docker_cmd(self, tail, network, pids=64, memory=None, repos=False, package_env=None, image=None):
        a = self.args
        name = "dgxsbx-" + uuid.uuid4().hex[:12]
        memory = memory or a.memory
        extra = []
        if repos and getattr(a, "repos_dir", ""):
            extra = ["-v", a.repos_dir + ":/repos:ro"] + GIT_ENV
        if package_env:
            extra += ["-v", package_env["directory"] + ":/work/_site:ro", "-e", "PYTHONPATH=/work/_site"]
        cmd = ["docker", "run", "--rm", "-i", "--name", name,
               "--network", network, "--memory", memory, "--memory-swap", memory,
               "--cpus", str(a.cpus), "--pids-limit", str(pids), "--read-only",
               "--tmpfs", "/work:rw,size=512m,mode=1777", "--workdir", "/work",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", "65534:65534", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/work",
               "-e", "TMPDIR=/work"] + extra + [
               image or (package_env["image"] if package_env else a.image)] + tail

        def kill():
            try:
                subprocess.run(["docker", "kill", name], capture_output=True, timeout=15)
            except (subprocess.TimeoutExpired, OSError):
                # kill не успел: принудительно удаляем контейнер
                try:
                    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        return cmd, kill

    def _run_isolated(self, tail, local_tail, stdin, timeout, network, pids=64, memory=None, repos=False,
                      package_env=None, image=None, **limits):
        """tail — команда внутри образа; local_tail — её аналог для --unsafe-local."""
        if self.args.unsafe_local:
            with tempfile.TemporaryDirectory() as cwd:
                return self._exec([sys.executable, "-I"] + local_tail, stdin, timeout, cwd=cwd, **limits)
        cmd, kill = self._docker_cmd(tail, network, pids, memory, repos, package_env, image)
        return self._exec(cmd, stdin, timeout, kill, **limits)

    def network_for(self, requested: bool) -> str:
        """Docker-сеть для запуска: общая при --allow-network, по запросу при --network-on-request, иначе none."""
        a = self.args
        if a.allow_network or (getattr(a, "network_on_request", False) and requested):
            return a.network_name
        return "none"

    def _acquire(self):
        return self.slots.acquire(blocking=False)

    # ---- операции ---------------------------------------------------------------------------
    @contextlib.contextmanager
    def _session_lock(self, key, wait):
        """Запуски одной сессии идут по очереди: иначе перекрывающиеся запросы теряют служебные файлы друг друга
        (например, запрос, брошенный клиентом, но ещё выполняющийся, удалил бы свежий файл следующего).
        Ожидание ограничено wait секундами; результат контекста — получена ли очередь (False: сессия занята)."""
        if not key:
            yield True
            return
        with self._session_guard:
            entry = self._session_locks.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        got = False
        try:
            got = entry[0].acquire(timeout=wait)
            yield got
        finally:
            if got:
                entry[0].release()
            with self._session_guard:
                entry[1] -= 1
                if entry[1] == 0:
                    self._session_locks.pop(key, None)

    def run(self, code: str, network: bool = False, files=None, session=None, shell: bool = False,
            timeout=None, skills=None) -> dict:
        with self._session_lock(session, getattr(self.args, "session_wait", SESSION_WAIT_S)) as got:
            if not got:
                return {"error": "busy"}
            return self._run(code, network, files, session, shell, timeout, skills)

    def _run(self, code: str, network: bool = False, files=None, session=None, shell: bool = False,
             timeout=None, skills=None) -> dict:
        if not self._acquire():
            return {"error": "busy"}
        try:
            host_bash = shell and bool(getattr(self.args, "host_bash", False))
            if host_bash and network:
                return {"error": "Host bash has no network access; use the Docker sandbox for network requests"}
            network = "none" if host_bash else self.network_for(network)
            nonce = uuid.uuid4().hex
            marker = ("\n@@DGX-FILES:" + nonce + "@@\n").encode()
            files = list(files or [])
            if any(f["name"].split("/", 1)[0] in (".skills", "_site") for f in files):
                return {"error": ".skills and _site are reserved for installed resources"}
            if session:
                # служебные файлы прошлых запусков диалога; одноимённый файл из запроса главнее
                taken = {f["name"] for f in files}
                files += [f for f in self.sessions.load(session) if f["name"] not in taken
                          and f["name"].split("/", 1)[0] not in ("_site", ".skills")]
            try:
                skill_files = self.shared.skill_files(skills if skills is not None else [])
                files += skill_files
            except (shared_chats.ApiError, OSError) as error:
                return {"error": "Cannot load skill resources: " + str(error)}
            request = json.dumps({"code": code, "files": files, "nonce": nonce, "shell": bool(shell),
                                  "session": bool(session)}).encode("utf-8")
            if len(request) > MAX_EXEC_BODY:
                return {"error": "Conversation files, session files and skill resources exceed the execution payload limit"}
            # Таймаут по умолчанию — из аргументов сервера; просьба модели может его только увеличить, до MAX_RUN_TIMEOUT
            limit_s = self.args.timeout
            if timeout is not None:
                limit_s = max(limit_s, min(float(timeout), MAX_RUN_TIMEOUT))
            if host_bash:
                unit = "dgx-bash-" + uuid.uuid4().hex
                helper = HOST_BASH_HELPER
                def stop_unit():
                    try:
                        subprocess.run(["sudo", "-n", helper, "stop", unit], capture_output=True, timeout=20)
                    except (OSError, subprocess.TimeoutExpired):
                        pass  # RuntimeMaxSec also bounds the unit if its stop request fails.
                res = self._exec(["sudo", "-n", helper, "run", unit], request, limit_s, stop_unit,
                                 tail_keep=FILES_TAIL_BYTES, marker=marker)
            else:
                try:
                    package_env = self.pip.environment(session)
                except (shared_chats.ApiError, OSError, ValueError) as error:
                    return {"error": str(error)}
                res = self._run_isolated(
                    ["python", "-I", "-c", BOOT], ["-c", BOOT], request, limit_s, network,
                    repos=True, package_env=package_env, tail_keep=FILES_TAIL_BYTES, marker=marker)
            exit_code = -1 if res.timed_out else res.returncode
            out_len, out_files, skipped, present = res.seen_out, [], [], None
            at = res.tail.rfind(marker) if res.tail else -1
            if at >= 0:
                # всё после маркера — блок файлов, а не вывод программы
                out_len = res.seen_out - (len(res.tail) - at)
                try:
                    block = json.loads(res.tail[at + len(marker):])
                    out_files, skipped = block.get("files") or [], block.get("skipped") or []
                    present = block.get("present")
                except ValueError:
                    pass
            if session and present is not None:
                # служебные файлы остаются на сервере, клиенту их не отдаём
                changed = [f for f in out_files if is_service_name(f.get("name"))]
                out_files = [f for f in out_files if not is_service_name(f.get("name"))]
                try:
                    self.sessions.apply(session, changed, present)
                except OSError:
                    pass
            over_out = res.overflow and out_len > MAX_STREAM_BYTES
            return {
                "status": classify(exit_code, res.timed_out, res.overflow),
                "stdout": clip(res.out[:out_len], out_len, over_out),
                "stderr": clip(res.err, res.seen_err, res.overflow and res.seen_err > MAX_STREAM_BYTES),
                "exit_code": exit_code, "timed_out": res.timed_out,
                "execution": "host" if host_bash else "sandbox",
                # была ли у контейнера сеть: клиент и модель должны знать, дали ли им интернет
                "network": network != "none",
                "truncated": out_len > MAX_OUTPUT_BYTES or res.seen_err > MAX_OUTPUT_BYTES,
                "files": out_files, "files_skipped": skipped,
                "duration_ms": int((time.monotonic() - res.started) * 1000),
            }
        finally:
            self.slots.release()

    def worker(self, script: str, stdin: bytes, limit: int, network: str = "none",
               timeout: float = PDF_TIMEOUT, pids: int = 64, memory=None, image=None, executable="python") -> dict:
        """Запуск worker-скрипта: PDF — без сети, fetch_url.py — в сети песочницы."""
        if not self._acquire():
            return {"error": "busy"}
        try:
            # stdout держим до limit+1 байт (чтобы заметить превышение), остальное убивает процесс
            res = self._run_isolated(
                [executable, "-I", f"{IMAGE_WORKER_DIR}/{script}"], [str(WORKER_DIR / script)],
                stdin, timeout, network, pids=pids, memory=memory, image=image, keep_out=limit + 1, keep_err=MAX_OUTPUT_BYTES,
                kill_after=limit + 1)
            if res.timed_out:
                return {"error": "timeout"}
            if res.overflow or res.seen_out > limit:
                return {"error": "result too large"}
            try:
                data = json.loads(res.out)
            except ValueError:
                # у трейсбэка важен конец: там само исключение
                return {"error": res.err.decode("utf-8", "replace")[-400:] or "worker failed"}
            return data
        finally:
            self.slots.release()


def valid_url(url):
    """Адрес для чтения страниц и картинок: http(s) без пробелов и управляющих символов, не длиннее MAX_URL_LENGTH."""
    return (isinstance(url, str) and bool(url.strip()) and len(url) <= MAX_URL_LENGTH
            and not any(c.isspace() or ord(c) < 32 for c in url.strip())
            and url.strip().lower().startswith(("http://", "https://")))


class RunnerBackend:
    """Что оркестратору нужно от песочницы (orch_tools.ToolBox): запуск кода, чтение страниц и картинок, PDF.

    Те же операции, что у маршрутов /run, /fetch, /image, /screenshot и /pdf/create, но вызываются внутри процесса."""

    def __init__(self, runner):
        self.runner = runner
        self.host_bash = bool(getattr(runner.args, "host_bash", False))

    def can_fetch(self):
        return self.runner.network_for(True) != "none"

    can_network = can_fetch

    def can_browser(self):
        return bool(getattr(self.runner.args, 'browser_image', '')) and not self.runner.args.unsafe_local

    def browser(self, request, network):
        if not self.can_browser():
            return {'error': 'Playwright browser is not enabled on the server'}
        if network is not True:
            return {'error': 'Browser requires user network permission'}
        try:
            payload = browser_request.validate_request(request, min(self.runner.args.timeout, 20.0))
        except (ValueError, TypeError) as error:
            return {'error': str(error)}
        net = self.runner.network_for(True)
        if net == 'none':
            return {'error': 'Network access is disabled on the server'}
        limit = min(60.0, max(min(self.runner.args.timeout, 20.0), payload['timeout']))
        payload['timeout'] = max(0.5, limit - 2)  # Leave time for JSON/driver shutdown within the existing outer deadline.
        started = time.monotonic()
        result = self.runner.worker('browser_playwright.py', json.dumps(payload, ensure_ascii=False).encode(), 32 * 1024**2,
            network=net, timeout=limit, pids=SHOT_PIDS, memory=SHOT_MEMORY,
            image=self.runner.args.browser_image, executable='/opt/playwright-venv/bin/python')
        if result.get('error') == 'timeout':
            result = {'status': 'timeout', 'timed_out': True, 'exit_code': -1,
                      'stdout': '', 'stderr': 'Browser exceeded its total time budget', 'files': []}
        if not result.get('error'):
            result.update(network=True, execution='browser', duration_ms=round((time.monotonic()-started)*1000))
        return result

    def can_pip(self):
        return self.runner.pip.enabled

    def run(self, code, network, files, session, shell, timeout, skills=None):
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return {"error": "код слишком длинный"}
        parsed, problem = parse_input_files(files, self.runner.cache)
        if problem:
            return {"error": "файлы диалога недоступны коду: %s" % problem[1]}
        return self.runner.run(code, network is True, parsed, session, shell is True, timeout, skills)

    def _page_worker(self, script, url, limit, **extra):
        if not valid_url(url):
            return {"error": "некорректный адрес"}
        net = self.runner.network_for(True)
        if net == "none":
            return {"error": "доступ в интернет на сервере выключен"}
        payload = json.dumps(dict({"url": url.strip()}, **extra.pop("payload", {}))).encode()
        return self.runner.worker(script, payload, limit, network=net, **extra)

    def fetch(self, url):
        return self._page_worker("fetch_url.py", url, MAX_FETCH_RESULT_BYTES, timeout=FETCH_TIMEOUT)

    def image(self, url):
        return self._page_worker("fetch_image.py", url, MAX_IMAGE_RESULT_BYTES, timeout=IMAGE_TIMEOUT)

    def screenshot(self, url, part):
        if not 1 <= part <= MAX_SHOT_PART:
            return {"error": "часть страницы от 1 до %d" % MAX_SHOT_PART}
        return self._page_worker("screenshot_url.py", url, MAX_IMAGE_RESULT_BYTES, timeout=SHOT_TIMEOUT,
                                 pids=SHOT_PIDS, memory=SHOT_MEMORY, payload={"part": part})

    def pdf_extract(self, data):
        if not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
            return {"error": "не PDF или файл больше 16 МиБ"}
        return self.runner.worker("extract_pdf.py", data, MAX_PDF_TEXT_BYTES, timeout=PDF_EXTRACT_TIMEOUT)

    def pdf(self, title, content):
        if len(content.encode("utf-8")) > MAX_CONTENT_BYTES:
            return {"error": "документ слишком длинный"}
        payload = json.dumps({"title": title or "", "content": content}).encode()
        return self.runner.worker("render_pdf.py", payload, MAX_PDF_RESULT_BYTES)


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def load_token(token_file):
    """Токен из файла или из DGX_SANDBOX_TOKEN; пустая строка — без авторизации (только для loopback)."""
    if token_file:
        token = Path(token_file).read_text(encoding="utf-8").strip()
        if len(token) < 24:
            sys.exit(f"токен в {token_file} слишком короткий (нужно не меньше 24 символов)")
        return token
    return os.environ.get("DGX_SANDBOX_TOKEN", "").strip()


def load_accounts(path):
    """Proxy credentials are distinct from public API keys and from each other."""
    if not path:
        return {}
    try:
        users = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        if not isinstance(users, dict) or not 1 <= len(users) <= 64:
            raise ValueError
        tokens = set()
        for name, token in users.items():
            if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", name)
                    or not isinstance(token, str) or not re.fullmatch(r"[!-~]{24,256}", token)
                    or token in tokens):
                raise ValueError
            tokens.add(token)
        return users
    except (OSError, ValueError):
        raise SystemExit("Invalid sandbox accounts file") from None


class AccountRunners:
    def __init__(self, root, accounts, legacy=""):
        self.root = root
        self.tokens = {name: ("Bearer " + token).encode() for name, token in accounts.items()}
        self.runners = {legacy: root} if legacy else {}
        self.lock = threading.Lock()

    def resolve(self, token):
        account = None
        for name, expected in self.tokens.items():
            if hmac.compare_digest(token, expected):
                account = name
        if account is None:
            return None
        with self.lock:
            if account not in self.runners:
                args = copy.copy(self.root.args)
                cache = Path(args.cache_dir).expanduser()
                args.account = account
                args.cache_dir = str(cache.parent / "accounts" / account / cache.name)
                args.shared_dir = str(self.root.shared.directory / "accounts" / account)
                self.runners[account] = Runner(args, parent=self.root)
            return self.runners[account]


def make_handler(runner: Runner, token: str = "", accounts=None):
    expected = ("Bearer " + token).encode("utf-8") if token else b""

    class Handler(BaseHTTPRequestHandler):
        def _authorized(self):
            """Постоянное по времени сравнение; без настроенного токена пускаем только loopback-запуск."""
            given = (self.headers.get("Authorization") or "").encode("utf-8")
            self.runner = accounts.resolve(given) if accounts else runner
            if accounts:
                if self.runner is not None:
                    return True
            elif not expected or hmac.compare_digest(given, expected):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def _send(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            deflated = False
            # крупные ответы (файлы результата в base64) сжимаем, если клиент это принимает: канал до клиента медленный
            if len(body) > COMPRESS_MIN_BYTES and "deflate" in (self.headers.get("Accept-Encoding") or ""):
                body = zlib.compress(body, 3)
                deflated = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if deflated:
                self.send_header("Content-Encoding", "deflate")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _shared_call(self, func):
            """Вызов SharedApi: (статус, словарь) уходит JSON-ом, (имя, байты) — файлом, ApiError — ошибкой с кодом."""
            try:
                status, payload = func()
            except shared_chats.ApiError as error:
                return self._send(error.status, {"error": error.message})
            if isinstance(payload, tuple):
                data = payload[1]
                self.send_response(status)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self._send(status, payload)

        def _shared_get(self):
            parts = urlsplit(self.path)
            query = {key: values[0] for key, values in parse_qs(parts.query).items()}
            if self.runner.orch_api is not None and self.runner.orch_api.handles("GET", parts.path):
                return self._shared_call(lambda: self.runner.orch_api.get(parts.path, query))
            self._shared_call(lambda: self.runner.shared_api.get(parts.path, query))

        def _shared_post(self):
            data = self._read_json(MAX_SHARED_BODY)
            if data is None:
                return
            parts = urlsplit(self.path)
            if self.runner.orch_api is not None and self.runner.orch_api.handles("POST", parts.path):
                return self._shared_call(lambda: self.runner.orch_api.post(parts.path, data))
            self._shared_call(lambda: self.runner.shared_api.post(parts.path, data))

        def _shared_put(self):
            """PUT /shared/chats/<id>/files?name=<имя>: байты файла чата (можно с Content-Encoding: deflate)."""
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad length"})
            if length <= 0 or length > MAX_SHARED_FILE_BODY:
                self._drain(length)
                return self._send(413, {"error": "body too large"})
            body = self.rfile.read(length)
            deflated = (self.headers.get("Content-Encoding") or "").lower() == "deflate"
            parts = urlsplit(self.path)
            query = {key: values[0] for key, values in parse_qs(parts.query).items()}
            self._shared_call(lambda: self.runner.shared_api.put_file(parts.path, query, body, deflated))

        def _read_json(self, limit):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send(400, {"error": "bad length"})
                return None
            if length <= 0 or length > limit:
                self._send(413, {"error": "body too large"})
                return None
            try:
                data = json.loads(self.rfile.read(length))
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self._send(400, {"error": "bad json"})
                return None
            return data

        def _worker_reply(self, result):
            if result.get("error") == "busy":
                return self._send(429, result)
            if "error" in result:
                return self._send(422, result)
            self._send(200, result)

        def do_GET(self):
            if not self._authorized():
                return
            if re.fullmatch(r"/shared/asr/jobs/[0-9a-f]{32}", self.path):
                return self._asr_call("GET")
            if self.path.startswith("/shared/"):
                if self.path.startswith("/shared/pip/"):
                    return self._pip_call("GET")
                return self._shared_get()
            if self.path == "/health":
                self._send(200, {"ok": True, "isolated": not self.runner.args.unsafe_local,
                                 "network": self.runner.args.allow_network or self.runner.args.network_on_request,
                                 "network_mode": ("always" if self.runner.args.allow_network else
                                                  "on_request" if self.runner.args.network_on_request else "off"),
                                 "pdf": True, "files": True, "file_cache": True, "timeout_s": self.runner.args.timeout,
                                 "repos": bool(getattr(self.runner.args, "repos_dir", "")), "shared_chats": True,
                                 "orchestrator": self.runner.orch is not None,
                                 "fetch": self.runner.network_for(True) != "none",
                                 "host_bash": bool(getattr(self.runner.args, "host_bash", False)),
                                 "image_service": self.runner.image_service is not None, "dgx_status": True,
                                 "skill_packages": True, "pip": self.runner.pip.enabled, "tmpfs_mb": 512,
                                 "asr": self.runner.transcriber is not None,
                                 "playwright": RunnerBackend(self.runner).can_browser()})
            elif self.path == "/dgx/status":
                self._send(200, dgx_status.collect())
            elif self.path == "/services/images":
                self._image_service("status")
            elif self.path.startswith("/services/images/api/"):
                self._image_service_api("GET")
            else:
                self._send(404, {"error": "not found"})

        def _drain(self, length):
            """Умеренно большое тело вычитываем и выбрасываем: иначе клиент получит обрыв соединения вместо ответа."""
            remaining = length if 0 < length <= 4 * MAX_INPUT_BYTES else 0
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, READ_CHUNK))
                if not chunk:
                    break
                remaining -= len(chunk)

        def do_PUT(self):
            """PUT /files/<sha256>: байты файла в кэш; тело может быть сжато (Content-Encoding: deflate)."""
            if not self._authorized():
                return
            if self.path.startswith("/shared/"):
                return self._shared_put()
            match = re.match(r"^/files/([0-9a-f]{64})$", self.path)
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad length"})
            if not match:
                self._drain(length)
                return self._send(404, {"error": "not found"})
            sha = match.group(1)
            # тело читаем до конца даже при отказе: иначе клиент получит обрыв вместо понятного ответа
            if length <= 0 or length > MAX_INPUT_BYTES + 4096:
                self._drain(length)
                return self._send(413, {"error": "body too large"})
            body = self.rfile.read(length)
            if (self.headers.get("Content-Encoding") or "").lower() == "deflate":
                try:
                    decoder = zlib.decompressobj()
                    body = decoder.decompress(body, MAX_INPUT_BYTES + 1)
                    if decoder.unconsumed_tail or len(body) > MAX_INPUT_BYTES:
                        return self._send(413, {"error": "file too large"})
                except zlib.error:
                    return self._send(400, {"error": "bad compressed body"})
            elif len(body) > MAX_INPUT_BYTES:
                return self._send(413, {"error": "file too large"})
            if hashlib.sha256(body).hexdigest() != sha:
                return self._send(400, {"error": "hash mismatch"})
            self.runner.cache.store(sha, body)
            self._send(200, {"stored": True, "size": len(body)})

        def _image_service(self, action, profile=""):
            if self.runner.image_service is None:
                return self._send(503, {"error": "Image lifecycle is not configured"})
            try:
                service = self.runner.image_service
                result = service.action(action, profile) if profile else service.action(action)
                self._send(409 if result["status"] == "busy" else 200, result)
            except shared_chats.ApiError as error:
                self._send(error.status, {"error": error.message})

        def _image_service_api(self, method):
            if self.runner.image_service is None:
                return self._send(503, {"error": "Image lifecycle is not configured"})
            body = self._read_json(MAX_RUN_BODY) if method == "POST" else None
            if method == "POST" and body is None:
                return
            try:
                args = (method, self.path[len("/services/images/api"):], body)
                service = self.runner.image_service
                result = service.api(*args, owner=self.runner.account) if self.runner.account else service.api(*args)
                self._send(200, result)
            except shared_chats.ApiError as error:
                self._send(error.status, {"error": error.message})
            except orchestrator.LlmError as error:
                self._send(502, {"error": error.message})

        def _pip_call(self, method):
            data = self._read_json(8192) if method == "POST" else None
            if method == "POST" and data is None:
                return
            from urllib.parse import parse_qs, urlsplit
            route = urlsplit(self.path)
            parts = route.path.split("/")[3:]
            try:
                if method == "POST" and parts == ["plan"]:
                    result = self.runner.pip.create(data.get("packages"), data.get("session"))
                elif len(parts) == 1 and method == "GET":
                    result = self.runner.pip.get(parts[0], parse_qs(route.query).get("session", [None])[0])
                elif len(parts) == 2 and method == "POST" and parts[1] in ("approve", "deny", "cancel", "status"):
                    if parts[1] == "status":
                        result = self.runner.pip.get(parts[0], data.get("session"))
                    elif parts[1] == "cancel":
                        result = self.runner.pip.cancel(parts[0], data.get("session"))
                    else:
                        result = self.runner.pip.decide(parts[0], data.get("session"), parts[1] == "approve",
                                                   remember=data.get("remember") is True)
                else:
                    raise shared_chats.ApiError(404, "pip endpoint not found")
                self._send(200, result)
            except shared_chats.ApiError as error:
                self._send(error.status, {"error": error.message})

        def _asr_call(self, method):
            jobs = self.runner.asr_jobs
            if jobs is None:
                return self._send(503, {"error": "Распознавание аудио не настроено"})
            try:
                if method == "GET":
                    return self._send(200, jobs.get(self.path.rsplit("/", 1)[1]))
                payload = self._read_json(4096)
                if payload is None:
                    return
                name, sha, size = (payload.get(key) for key in ("name", "sha256", "size"))
                if (not isinstance(sha, str) or not SHA256_RE.fullmatch(sha)
                        or type(size) is not int or not 0 < size <= 16 * 1024 * 1024):
                    raise shared_chats.ApiError(400, "Неверный хеш или размер аудиофайла (до 16 МБ)")
                name = shared_chats.clean_name(name)
                if not self.runner.cache.ensure(sha, size):
                    raise shared_chats.ApiError(404, "Аудиофайл ещё не загружен")
                try:
                    data = self.runner.cache.read(sha)
                except OSError as exc:
                    raise shared_chats.ApiError(404, "Аудиофайл исчез из кэша") from exc
                self._send(202, jobs.start(name, data, payload.get("language", "")))
            except shared_chats.ApiError as error:
                self._send(error.status, {"error": error.message})

        def do_POST(self):
            if not self._authorized():
                return
            if self.path == "/shared/asr/jobs":
                return self._asr_call("POST")
            if self.path.startswith("/shared/pip/"):
                return self._pip_call("POST")
            if self.path == "/dgx/status":
                data = self._read_json(1024)
                if data is None:
                    return
                if data:
                    return self._send(400, {"error": "dgx_status takes no arguments"})
                return self._send(200, dgx_status.collect())
            if self.path.startswith("/shared/"):
                return self._shared_post()
            if self.path.startswith("/services/images/api/"):
                return self._image_service_api("POST")
            if self.path in ("/services/images/start", "/services/images/stop", "/services/images/status"):
                options = self._read_json(1024)
                if options is None:
                    return
                return self._image_service(self.path.rsplit("/", 1)[1], options.get("image_backend", ""))
            if self.path == "/run":
                data = self._read_json(MAX_RUN_BODY)
                if data is None:
                    return
                if "pip" in data:
                    return self._send(400, {"error": "Use the approved pip plan API; inline pip execution is forbidden"})
                if 'browser' in data:
                    if set(data) - {'browser', 'network'}:
                        return self._send(400, {'error': 'Browser runs cannot include code, sessions or conversation files'})
                    return self._worker_reply(RunnerBackend(self.runner).browser(data['browser'], data.get('network') is True))
                code = data.get("code")
                if not isinstance(code, str) or not code.strip():
                    return self._send(400, {"error": "code is required"})
                if len(code.encode("utf-8")) > MAX_CODE_BYTES:
                    return self._send(413, {"error": "code too large"})
                timeout = data.get("timeout")
                if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                            or timeout <= 0):
                    return self._send(400, {"error": "bad timeout"})
                session = data.get("session")
                if session is not None and not (isinstance(session, str) and SESSION_KEY_RE.match(session)):
                    return self._send(400, {"error": "bad session"})
                files, problem = parse_input_files(data.get("files"), self.runner.cache)
                if problem:
                    extra = problem[2] if len(problem) > 2 else {}
                    return self._send(problem[0], dict({"error": problem[1]}, **extra))
                result = self.runner.run(code, data.get("network") is True, files, session, data.get("shell") is True,
                                    timeout, data.get("skills"))
                return self._send(429 if result.get("error") == "busy" else 200, result)

            if self.path in ("/fetch", "/image", "/screenshot"):
                data = self._read_json(8192)
                if data is None:
                    return
                url = data.get("url")
                if not valid_url(url):
                    return self._send(400, {"error": "bad url"})
                net = self.runner.network_for(True)
                if net == "none":
                    return self._send(503, {"error": "network disabled"})
                payload = json.dumps({"url": url.strip()}).encode()
                if self.path == "/screenshot":
                    part = data.get("part", 1)
                    if isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= MAX_SHOT_PART:
                        return self._send(400, {"error": "bad part"})
                    payload = json.dumps({"url": url.strip(), "part": part}).encode()
                    return self._worker_reply(self.runner.worker(
                        "screenshot_url.py", payload, MAX_IMAGE_RESULT_BYTES, network=net, timeout=SHOT_TIMEOUT,
                        pids=SHOT_PIDS, memory=SHOT_MEMORY))
                if self.path == "/image":
                    return self._worker_reply(self.runner.worker(
                        "fetch_image.py", payload, MAX_IMAGE_RESULT_BYTES, network=net, timeout=IMAGE_TIMEOUT))
                return self._worker_reply(self.runner.worker(
                    "fetch_url.py", payload, MAX_FETCH_RESULT_BYTES, network=net, timeout=FETCH_TIMEOUT))

            if self.path == "/pdf/extract":
                data = self._read_json(MAX_PDF_BYTES * 4 // 3 + 1024)
                if data is None:
                    return
                try:
                    pdf = base64.b64decode(data.get("pdf_base64") or "", validate=True)
                except (binascii.Error, ValueError, TypeError):
                    return self._send(400, {"error": "bad base64"})
                if not pdf.startswith(b"%PDF-"):
                    return self._send(400, {"error": "not a pdf"})
                if len(pdf) > MAX_PDF_BYTES:
                    return self._send(413, {"error": "pdf too large"})
                return self._worker_reply(self.runner.worker("extract_pdf.py", pdf, MAX_PDF_TEXT_BYTES, timeout=PDF_EXTRACT_TIMEOUT))

            if self.path == "/pdf/create":
                data = self._read_json(MAX_CONTENT_BYTES + 4096)
                if data is None:
                    return
                content = data.get("content")
                if not isinstance(content, str) or not content.strip():
                    return self._send(400, {"error": "content is required"})
                if len(content.encode("utf-8")) > MAX_CONTENT_BYTES:
                    return self._send(413, {"error": "content too large"})
                payload = json.dumps({"title": data.get("title") or "", "content": content}).encode()
                return self._worker_reply(self.runner.worker("render_pdf.py", payload, MAX_PDF_RESULT_BYTES))

            self._send(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--image", default="dgx-sandbox:latest")
    p.add_argument('--browser-image', default=os.environ.get('DGX_SANDBOX_BROWSER_IMAGE', ''),
                   help='separate trusted Playwright image; empty disables browser_playwright')
    p.add_argument("--host-bash", action="store_true",
                   default=os.environ.get("DGX_SANDBOX_HOST_BASH") == "1",
                   help="run_bash runs in a systemd host unit via the installed root-owned helper; no network")
    p.add_argument("--allow-pip", action="store_true", default=os.environ.get("DGX_SANDBOX_ALLOW_PIP") == "1",
                   help="enable user-approved Python wheel installations through the dedicated PyPI-only network")
    p.add_argument("--image-container", default=os.environ.get("DGX_SANDBOX_IMAGE_CONTAINER", ""),
                   help="enable on-demand lifecycle for this existing fixed Docker container (requires --sd-url)")
    p.add_argument("--timeout", type=float, default=60.0)
    p.add_argument("--memory", default="3g")
    p.add_argument("--cache-dir", default="~/.cache/dgx-sandbox/files",
                   help="кэш файлов диалога по sha256 (PUT /files/<sha256>)")
    p.add_argument("--cache-max-gb", type=float, default=4.0, help="предел размера кэша файлов")
    p.add_argument("--repos-dir", default=os.environ.get("DGX_SANDBOX_REPOS_DIR", ""),
                   help="каталог с git-репозиториями пользователя: монтируется в /repos контейнеров /run ТОЛЬКО на чтение "
                        "(код и bash могут читать историю и файлы, но не менять оригиналы); пусто — не монтируется. "
                        "Можно задать переменной DGX_SANDBOX_REPOS_DIR (удобно для drop-in systemd)")
    p.add_argument("--shared-dir", default=os.environ.get("DGX_SANDBOX_SHARED_DIR", ""),
                   help="хранилище общих чатов для вкладки «Общие» приложения (SQLite и файлы по sha256): постоянные данные, не кэш; "
                        "пусто — <cache-dir>-shared (только для проверок). На DGX задаётся переменной DGX_SANDBOX_SHARED_DIR (drop-in systemd)")
    p.add_argument("--llm-url", default=os.environ.get("DGX_SANDBOX_LLM_URL", ""),
                   help="адрес сервера модели (OpenAI-совместимый, например http://127.0.0.1:8002): включает оркестратор ответов "
                        "(маршруты /shared/jobs). Пусто — оркестратор выключен. Переменная DGX_SANDBOX_LLM_URL")
    p.add_argument("--llm-key-file", default=os.environ.get("DGX_SANDBOX_LLM_KEY_FILE", ""),
                   help="файл с ключом API сервера модели (Bearer), если он его требует")
    p.add_argument("--sd-url", default=os.environ.get("DGX_SANDBOX_SD_URL", ""),
                   help="адрес sd-server (например http://127.0.0.1:8010): генерация изображений оркестратором")
    p.add_argument("--searx-url", default=os.environ.get("DGX_SANDBOX_SEARX_URL", ""),
                   help="адрес SearXNG (например http://127.0.0.1:8888, JSON включён): поиск в интернете для оркестратора. "
                        "Пусто — без web_search. Переменная DGX_SANDBOX_SEARX_URL")
    p.add_argument("--system-prompt-file", default=os.environ.get("DGX_SANDBOX_SYSTEM_PROMPT_FILE", ""),
                   help="файл системного промпта оркестратора по умолчанию (клиент может прислать свой)")
    p.add_argument("--cpus", type=float, default=8.0)
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--allow-network", action="store_true",
                   help="дать /run исходящий интернет через сеть --network-name "
                        "(сначала выполните setup_network.sh: он закрывает LAN и localhost)")
    p.add_argument("--network-on-request", action="store_true",
                   help="давать сеть --network-name только запросам /run с {\"network\": true} (клиент спрашивает "
                        "пользователя); остальным запускам — без сети. Нужен тот же setup_network.sh")
    p.add_argument("--network-name", default="dgx-sandbox-net")
    p.add_argument("--token-file", default="",
                   help="файл с токеном: все запросы должны нести «Authorization: Bearer <токен>» "
                        "(обязателен, если --host не loopback)")
    p.add_argument("--image-switch-script", default=os.environ.get("DGX_SANDBOX_IMAGE_SWITCH_SCRIPT", ""))
    p.add_argument("--asr-url", default=os.environ.get("DGX_SANDBOX_ASR_URL", ""))
    p.add_argument("--asr-key-file", default=os.environ.get("DGX_SANDBOX_ASR_KEY_FILE", ""))
    p.add_argument("--asr-container", default=os.environ.get("DGX_SANDBOX_ASR_CONTAINER", ""))
    p.add_argument("--asr-idle", type=int, default=int(os.environ.get("DGX_SANDBOX_ASR_IDLE_S", "600")))
    p.add_argument("--image-min-gib", type=float, default=float(os.environ.get("DGX_SANDBOX_IMAGE_MIN_GIB", "0")))
    p.add_argument("--asr-min-gib", type=float, default=float(os.environ.get("DGX_SANDBOX_ASR_MIN_GIB", "5")))
    p.add_argument("--accounts-file", default=os.environ.get("DGX_SANDBOX_ACCOUNTS_FILE", ""),
                   help="JSON mapping stable account names to distinct proxy bearer tokens")
    p.add_argument("--legacy-account", default=os.environ.get("DGX_SANDBOX_LEGACY_ACCOUNT", ""),
                   help="give the named account access to the existing single-account store")
    p.add_argument("--unsafe-local", action="store_true",
                   help="выполнять без Docker (только для отладки, НЕТ изоляции)")
    args = p.parse_args()
    if args.allow_pip and args.unsafe_local:
        sys.exit("--allow-pip requires Docker isolation")
    if args.host_bash:
        if sys.platform != "linux" or not os.path.isfile(HOST_BASH_HELPER):
            sys.exit("--host-bash requires Linux and the installed root-owned host_bash.py helper")
        helper_info = os.stat(HOST_BASH_HELPER)
        if helper_info.st_uid != 0 or helper_info.st_mode & 0o022:
            sys.exit("host_bash.py must be owned by root and not writable by group/others")
    if args.asr_idle < 0 or not 0 < args.asr_min_gib <= 1024 or not 0 <= args.image_min_gib <= 1024:
        sys.exit("Invalid ASR idle timeout or memory threshold")
    if args.asr_container and (args.asr_container != "dgxchat-asr" or not args.asr_url or args.unsafe_local):
        sys.exit("--asr-container must be dgxchat-asr with a dedicated ASR URL")
    if args.image_container and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.image_container) or not args.sd_url):
        sys.exit("--image-container requires a valid fixed container name and --sd-url")
    if args.repos_dir:
        repos = os.path.realpath(os.path.expanduser(args.repos_dir))
        if not os.path.isdir(repos) or repos in ("/", os.path.realpath(os.path.expanduser("~"))):
            sys.exit(f"--repos-dir {args.repos_dir}: нужен существующий каталог с репозиториями (не / и не домашняя папка целиком)")
        args.repos_dir = repos
    token = load_token(args.token_file)
    accounts = load_accounts(args.accounts_file)
    if args.legacy_account and args.legacy_account not in accounts:
        sys.exit("--legacy-account must be named in --accounts-file")
    if accounts and args.unsafe_local:
        sys.exit("--accounts-file requires Docker isolation")
    if not token and not accounts and args.host not in LOOPBACK_HOSTS:
        sys.exit(f"--host {args.host} не loopback: задайте --token-file (или DGX_SANDBOX_TOKEN), "
                 "иначе код сможет выполнить любой узел сети")
    if (args.allow_network or args.network_on_request) and not args.unsafe_local:
        found = subprocess.run(["docker", "network", "inspect", args.network_name],
                               capture_output=True)
        if found.returncode != 0:
            sys.exit(f"сеть {args.network_name} не найдена: выполните sudo tools/sandbox/setup_network.sh")
    args.account = args.legacy_account
    runner = Runner(args)
    tenants = AccountRunners(runner, accounts, args.legacy_account) if accounts else None
    server = ThreadingHTTPServer((args.host, args.port), make_handler(runner, token, tenants))
    print(f"sandbox on {args.host}:{args.port} isolated={not args.unsafe_local} "
          f"network={'always' if args.allow_network else 'on_request' if args.network_on_request else 'off'} "
          f"auth={'accounts' if tenants else 'token' if token else 'none'} repos={args.repos_dir or 'off'}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
