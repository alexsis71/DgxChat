"""Снимок публичной веб-страницы. stdin: JSON {"url": "...", "part": 1}; stdout: JSON как у fetch_image.py
{url, name, mime, width, height, b64, vision_b64} плюс {part, parts, page_height} или {"error": "..."}.

Запускается в контейнере с сетью dgx-sandbox-net (как fetch_url.py: тот же разбор ссылки и проверка публичного адреса
для начального адреса; доступ к локальной сети закрывает файрвол этой сети). Страницу рисует Chromium без графической
оболочки, им управляем по DevTools-протоколу через pipe (--remote-debugging-pipe, без сети и без websocket): ключ
--screenshot у Chromium ждёт полной загрузки, а на новостных сайтах всегда висит какой-нибудь счётчик или реклама, которые
не отвечают, и снимок не получается вовсе. Здесь загрузку ждём не дольше NAV_WAIT_S и снимаем то, что уже нарисовано.
Высота страницы берётся из метрик документа (до MAX_HEIGHT), снимок режется на части по 1600 пикселей: так текст в части
остаётся читаемым после уменьшения для модели, а нужную часть (part) модель просит сама. Дальше картинка проходит ту же
обработку, что у show_image (fetch_image.normalize). После загрузки конечный адрес (после редиректов) проверяется на
публичность ещё раз.
"""
import base64
import fcntl
import hashlib
import io
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_image  # noqa: E402 — fail(), normalize()
import fetch_url  # noqa: E402 — check_public()

VIEW_WIDTH = 1280
MAX_HEIGHT = 6400
PART_HEIGHT = 1600
MIN_HEIGHT = 600
# Весь воркер должен уложиться в 55 с сервера и 70 с маршрута Caddy; срок считается от запуска процесса
TOTAL_BUDGET_S = 48.0
NAV_WAIT_S = 22.0      # сколько ждём событие load после перехода; потом снимаем то, что есть
GRACE_S = 6.0          # после первой содержательной отрисовки ждём завершения загрузки ещё столько и снимаем как есть
SETTLE_S = 1.2         # пауза после load: догружаются картинки и шрифты
CALL_TIMEOUT_S = 15.0
STARTED = time.monotonic()


def remaining():
    return STARTED + TOTAL_BUDGET_S - time.monotonic()


def find_browser():
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        path = shutil.which(name)
        if path:
            return path
    return None


# Страница считается загруженной по load или по networkAlmostIdle (не больше двух висящих запросов полсекунды): на сайтах
# с мёртвыми счётчиками и рекламой load не приходит никогда, а ждать из-за них полные NAV_WAIT_S незачем
DONE_EVENTS = ("load", "networkAlmostIdle")


def is_load_of(event, session, frame, loader, names=DONE_EVENTS):
    """Событие завершения загрузки именно того документа, который открыл наш Page.navigate: та же сессия, тот же кадр и тот
    же loaderId. Иначе ожидание закончилось бы от load старой about:blank (Chromium шлёт его заново при включении
    lifecycle-событий), от iframe или от другой вкладки, и страница попала бы на снимок недогруженной."""
    if event.get("method") != "Page.lifecycleEvent" or event.get("sessionId") != session:
        return False
    params = event.get("params", {})
    if params.get("name") not in names or params.get("frameId") != frame:
        return False
    # у навигации внутри того же документа loaderId нет: тогда достаточно совпадения кадра
    return loader is None or params.get("loaderId") == loader


class Cdp:
    """Минимальный клиент DevTools-протокола через --remote-debugging-pipe: Chromium читает команды из fd 3 и пишет
    ответы и события в fd 4, сообщения — JSON, разделённый нулевым байтом."""

    def __init__(self, cmd, env):
        a_read, a_write = os.pipe()
        b_read, b_write = os.pipe()
        # Chromium ждёт каналы строго на дескрипторах 3 (команды) и 4 (ответы). subprocess закрывает всё, кроме pass_fds, уже
        # после preexec_fn, поэтому нужные номера выставляем здесь, в родителе. Все свои концы сначала уводим на номера от 10,
        # чтобы dup2 в 3 и 4 ничего не затёр (новые pipe() легко получают именно 3 и 4)
        a_read_hi, self.to_browser, self.from_browser, b_write_hi = (
            fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in (a_read, a_write, b_read, b_write))
        for fd in (a_read, a_write, b_read, b_write):
            os.close(fd)
        os.dup2(a_read_hi, 3)
        os.dup2(b_write_hi, 4)
        os.set_inheritable(3, True)
        os.set_inheritable(4, True)
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     env=env, pass_fds=(3, 4), start_new_session=True)
        for fd in (3, 4, a_read_hi, b_write_hi):
            os.close(fd)
        self.events = queue.Queue()
        self.replies = {}
        self.cond = threading.Condition()
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        buffer = b""
        while True:
            try:
                chunk = os.read(self.from_browser, 65536)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while b"\0" in buffer:
                raw, buffer = buffer.split(b"\0", 1)
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if "id" in message:
                    with self.cond:
                        self.replies[message["id"]] = message
                        self.cond.notify_all()
                else:
                    self.events.put(message)

    def call(self, method, params=None, session=None, timeout=CALL_TIMEOUT_S):
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        os.write(self.to_browser, json.dumps(message).encode() + b"\0")
        deadline = time.monotonic() + min(timeout, max(remaining(), 1.0))
        with self.cond:
            while self.next_id not in self.replies:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(method)
                self.cond.wait(left)
            reply = self.replies.pop(self.next_id)
        if "error" in reply:
            raise RuntimeError("%s: %s" % (method, reply["error"].get("message", reply["error"])))
        return reply.get("result", {})

    def drain_events(self):
        """Выбрасывает накопленные события (например, старые lifecycle-события about:blank)."""
        try:
            while True:
                self.events.get_nowait()
        except queue.Empty:
            pass

    def wait_event(self, matches, timeout):
        """Первое событие, для которого matches(event) истинно, или None по истечении timeout; остальные пропускаются."""
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            try:
                event = self.events.get(timeout=left)
            except queue.Empty:
                return None
            if matches(event):
                return event

    def close(self):
        # Chromium порождает zygote, GPU и renderer: убиваем всю группу, иначе они ещё пишут в профиль, когда его удаляют
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        for fd in (self.to_browser, self.from_browser):
            try:
                os.close(fd)
            except OSError:
                pass


def trimmed_height(png):
    """Высота содержимого снимка: нижняя граница всего, что отличается от фона (цвет левого нижнего угла)."""
    from PIL import Image, ImageChops

    rgb = Image.open(io.BytesIO(png)).convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, rgb.height - 1)))
    box = ImageChops.difference(rgb, background).getbbox()
    bottom = box[3] + 24 if box else MIN_HEIGHT
    return max(MIN_HEIGHT, min(bottom, rgb.height))


def render(url, workdir):
    """(PNG байты снимка, высота страницы, конечный адрес)."""
    browser = find_browser()
    if not browser:
        fetch_image.fail("в песочнице нет браузера для снимков страниц")
    cmd = [browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
           "--hide-scrollbars", "--mute-audio", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--no-pings",
           "--disable-sync", "--force-device-scale-factor=1", "--lang=ru-RU", "--remote-debugging-pipe",
           "--user-data-dir=" + os.path.join(workdir, "profile"), "about:blank"]
    env = dict(os.environ, HOME=workdir, TMPDIR=workdir)
    cdp = Cdp(cmd, env)
    try:
        target = cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = cdp.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        cdp.call("Page.enable", session=session)
        cdp.call("Page.setLifecycleEventsEnabled", {"enabled": True}, session=session)
        cdp.call("Emulation.setDeviceMetricsOverride", {"width": VIEW_WIDTH, "height": PART_HEIGHT,
                                                        "deviceScaleFactor": 1, "mobile": False}, session=session)
        cdp.drain_events()
        navigated = cdp.call("Page.navigate", {"url": url}, session=session)
        if navigated.get("errorText"):
            fetch_image.fail("страница не открылась: " + navigated["errorText"])
        frame, loader = navigated.get("frameId"), navigated.get("loaderId")
        # load может не прийти никогда (висящие счётчики, реклама): после NAV_WAIT_S снимаем то, что нарисовано
        def mine(names):
            return lambda event: is_load_of(event, session, frame, loader, names)

        first = cdp.wait_event(mine(DONE_EVENTS + ("firstContentfulPaint",)), min(NAV_WAIT_S, max(remaining() - 12, 3.0)))
        loaded = first is not None and first["params"]["name"] in DONE_EVENTS
        if first is not None and not loaded:
            # страница уже что-то нарисовала, но загрузка не кончается (висящие счётчики): даём короткий срок и снимаем
            loaded = cdp.wait_event(mine(DONE_EVENTS), min(GRACE_S, max(remaining() - 12, 1.0))) is not None
        time.sleep(min(SETTLE_S, max(remaining() - 8, 0)))
        metrics = cdp.call("Page.getLayoutMetrics", session=session)
        size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
        # метрики макета на некоторых сайтах отдают только высоту окна: берём большее из них и высоты самого документа
        scroll = cdp.call("Runtime.evaluate", {
            "expression": "Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)",
            "returnByValue": True}, session=session).get("result", {}).get("value") or 0
        height = int(max(MIN_HEIGHT, min(max(float(size.get("height", 0)), float(scroll)), MAX_HEIGHT)))
        # Если документ «не выше окна», у сайта мог быть внутренний скролл или вёрстка по высоте окна: рисуем в окне
        # максимальной высоты, а пустое место внизу обрезаем по пикселям
        tall = height <= PART_HEIGHT + 8
        cdp.call("Emulation.setDeviceMetricsOverride", {"width": VIEW_WIDTH, "height": MAX_HEIGHT if tall else height,
                                                        "deviceScaleFactor": 1, "mobile": False}, session=session)
        time.sleep(min(0.8 if tall else 0.6, max(remaining() - 6, 0)))
        shot = cdp.call("Page.captureScreenshot", {"format": "png", "fromSurface": True}, session=session,
                        timeout=min(20.0, max(remaining() - 2, 3.0)))
        where = cdp.call("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, session=session)
        final_url = where.get("result", {}).get("value") or url
        if not loaded and not shot.get("data"):
            fetch_image.fail("страница не успела загрузиться")
        png = base64.b64decode(shot["data"])
        if tall:
            # обрезка по пикселям не должна резать то, что документ сам заявил как свою высоту (ленивая подгрузка, фон)
            height = max(trimmed_height(png), min(height, PART_HEIGHT))
        return png, height, final_url
    except TimeoutError as error:
        fetch_image.fail("браузер не ответил вовремя (%s)" % error)
    except RuntimeError as error:
        fetch_image.fail("ошибка браузера: %s" % error)
    finally:
        cdp.close()


def shot_name(url, part, parts):
    host = re.sub(r"[^\w\-]+", "_", urlsplit(url).hostname or "page", flags=re.UNICODE).strip("_")[:30] or "page"
    tail = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
    return "screenshot-%s-%s%s.jpg" % (host, tail, "-p%d" % part if parts > 1 else "")


def main():
    request = json.loads(sys.stdin.read())
    url = request.get("url")
    part = request.get("part", 1)
    if not isinstance(url, str) or not url.strip():
        fetch_image.fail("не указан адрес")
    if isinstance(part, bool) or not isinstance(part, int) or part < 1:
        fetch_image.fail("номер части должен быть целым числом от 1")
    url = url.strip()
    try:
        fetch_url.check_public(url)
    except ValueError as error:
        fetch_image.fail(str(error))
    from PIL import Image

    workdir = tempfile.mkdtemp()
    try:
        png, height, final_url = render(url, workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if final_url.startswith(("chrome-error:", "about:")):
        fetch_image.fail("страница не открылась (ошибка соединения)")
    # редиректы мог пройти сам браузер: конечный адрес тоже должен быть публичным
    try:
        fetch_url.check_public(final_url)
    except ValueError as error:
        fetch_image.fail("страница ведёт на недопустимый адрес: " + str(error))
    image = Image.open(io.BytesIO(png))
    image.load()
    height = min(height, image.height)
    parts = max(1, -(-height // PART_HEIGHT))
    if part > parts:
        fetch_image.fail("в снимке только %d частей (страница высотой %d пикселей)" % (parts, height))
    top = (part - 1) * PART_HEIGHT
    piece = image.convert("RGB").crop((0, top, image.width, min(top + PART_HEIGHT, height)))
    buffer = io.BytesIO()
    piece.save(buffer, "PNG")
    try:
        display, mime, size, vision = fetch_image.normalize(buffer.getvalue())
    except Exception as error:  # noqa: BLE001
        fetch_image.fail("не удалось обработать снимок: %s" % type(error).__name__)
    json.dump({"url": final_url, "name": shot_name(url, part, parts).replace(".jpg", ".png" if mime == "image/png" else ".jpg"),
               "mime": mime, "width": size[0], "height": size[1],
               "b64": base64.b64encode(display).decode("ascii"),
               "vision_b64": base64.b64encode(vision).decode("ascii"),
               "part": part, "parts": parts, "page_height": height}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
