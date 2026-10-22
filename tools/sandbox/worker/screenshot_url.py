"""Снимок публичной веб-страницы. stdin: JSON {"url": "...", "part": 1}; stdout: JSON как у fetch_image.py
{url, name, mime, width, height, b64, vision_b64} плюс {part, parts, page_height} или {"error": "..."}.

Запускается в контейнере с сетью dgx-sandbox-net (как fetch_url.py: тот же разбор ссылки и проверка публичного адреса
для начального адреса; доступ к локальной сети закрывает файрвол этой сети). Страницу рисует Chromium без графической
оболочки в окне 1280 пикселей шириной и высотой до 6400; пустое место внизу обрезается, снимок режется на части по 1600
пикселей по высоте: так текст в части остаётся читаемым после уменьшения для модели, а нужную часть (part) модель просит
сама. Дальше картинка проходит ту же обработку, что у show_image (fetch_image.normalize).
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_image  # noqa: E402 — fail(), normalize()
import fetch_url  # noqa: E402 — check_public()

VIEW_WIDTH = 1280
MAX_HEIGHT = 6400
PART_HEIGHT = 1600
BOTTOM_MARGIN = 24
SHOT_TIMEOUT = 40
VIRTUAL_TIME_MS = 8000


def find_browser():
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        path = shutil.which(name)
        if path:
            return path
    return None


def render(url, workdir):
    """PNG байты снимка окна VIEW_WIDTH x MAX_HEIGHT."""
    browser = find_browser()
    if not browser:
        fetch_image.fail("в песочнице нет браузера для снимков страниц")
    out = os.path.join(workdir, "shot.png")
    cmd = [browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
           "--hide-scrollbars", "--mute-audio", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--force-device-scale-factor=1", "--lang=ru-RU",
           "--user-data-dir=" + os.path.join(workdir, "profile"),
           "--window-size=%d,%d" % (VIEW_WIDTH, MAX_HEIGHT), "--virtual-time-budget=%d" % VIRTUAL_TIME_MS,
           "--screenshot=" + out, url]
    env = dict(os.environ, HOME=workdir, TMPDIR=workdir)
    try:
        subprocess.run(cmd, capture_output=True, timeout=SHOT_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        fetch_image.fail("страница не успела загрузиться за %d с" % SHOT_TIMEOUT)
    if not os.path.exists(out) or os.path.getsize(out) == 0:
        fetch_image.fail("не удалось получить снимок страницы")
    with open(out, "rb") as handle:
        return handle.read()


def content_height(image):
    """Высота содержимого: нижняя граница всего, что отличается от фона (цвет левого нижнего угла)."""
    from PIL import Image, ImageChops

    rgb = image.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, rgb.height - 1)))
    box = ImageChops.difference(rgb, background).getbbox()
    bottom = box[3] if box else min(rgb.height, PART_HEIGHT)
    return max(min(bottom + BOTTOM_MARGIN, rgb.height), min(PART_HEIGHT // 4, rgb.height))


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

    with tempfile.TemporaryDirectory() as workdir:
        png = render(url, workdir)
    image = Image.open(io.BytesIO(png))
    image.load()
    height = content_height(image)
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
    json.dump({"url": url, "name": shot_name(url, part, parts).replace(".jpg", ".png" if mime == "image/png" else ".jpg"),
               "mime": mime, "width": size[0], "height": size[1],
               "b64": base64.b64encode(display).decode("ascii"),
               "vision_b64": base64.b64encode(vision).decode("ascii"),
               "part": part, "parts": parts, "page_height": height}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
