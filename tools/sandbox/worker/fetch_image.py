"""Загрузка картинки по ссылке. stdin: JSON {"url": "..."}; stdout: JSON
{url, name, mime, width, height, b64, vision_b64} или {"error": "..."}.

Запускается в контейнере с сетью dgx-sandbox-net (как fetch_url.py: тот же разбор ссылки, проверки публичного адреса на
каждом редиректе). Картинку приводим к виду, который показывает приложение: JPEG или PNG (если есть прозрачность), сторона
не больше 2048. vision_b64 — уменьшенный JPEG (сторона до 1280, до 1,5 МБ), его можно показать модели.
"""
import base64
import hashlib
import io
import json
import os
import re
import sys
from urllib.parse import unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_url  # noqa: E402 — общий код скачивания и проверки адреса

MAX_DOWNLOAD = 10 * 1024 * 1024
MAX_PIXELS = 64_000_000
DISPLAY_SIDE = 2048
VISION_SIDE = 1280
DISPLAY_LIMIT = 6 * 1024 * 1024
VISION_LIMIT = 1_500_000


def fail(message):
    json.dump({"error": message}, sys.stdout, ensure_ascii=False)
    sys.exit(2)


def encode_jpeg(image, side, quality, limit):
    """JPEG с белым фоном под прозрачностью; качество снижается, пока размер не влезет в limit."""
    from PIL import Image

    work = image.copy()
    work.thumbnail((side, side))
    if work.mode in ("RGBA", "LA") or (work.mode == "P" and "transparency" in work.info):
        work = work.convert("RGBA")
        background = Image.new("RGB", work.size, (255, 255, 255))
        background.paste(work, mask=work.split()[-1])
        work = background
    else:
        work = work.convert("RGB")
    while True:
        buffer = io.BytesIO()
        work.save(buffer, "JPEG", quality=quality, optimize=True)
        if buffer.tell() <= limit or quality <= 40:
            return buffer.getvalue(), work.size
        quality -= 10


def normalize(content):
    """Возвращает (отображение: байты, mime, (ширина, высота)), (vision: байты JPEG)."""
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    image = Image.open(io.BytesIO(content))
    fmt = (image.format or "").upper()
    if fmt not in ("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF"):
        raise ValueError(f"формат картинки не поддерживается: {fmt or 'неизвестен'}")
    image.load()
    image = ImageOps.exif_transpose(image)
    has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    width, height = image.size
    if has_alpha:
        shown = image.convert("RGBA")
        shown.thumbnail((DISPLAY_SIDE, DISPLAY_SIDE))
        buffer = io.BytesIO()
        shown.save(buffer, "PNG", optimize=True)
        if buffer.tell() <= DISPLAY_LIMIT:
            display, mime, size = buffer.getvalue(), "image/png", shown.size
        else:
            display, size = encode_jpeg(image, DISPLAY_SIDE, 88, DISPLAY_LIMIT)
            mime = "image/jpeg"
    elif fmt == "JPEG" and max(width, height) <= DISPLAY_SIDE and len(content) <= DISPLAY_LIMIT:
        # исходный JPEG без перекодирования, если уже подходит
        display, mime, size = content, "image/jpeg", (width, height)
    else:
        display, size = encode_jpeg(image, DISPLAY_SIDE, 90, DISPLAY_LIMIT)
        mime = "image/jpeg"
    vision, _ = encode_jpeg(image, VISION_SIDE, 85, VISION_LIMIT)
    return display, mime, size, vision


def file_name(url, mime):
    base = os.path.basename(unquote(urlsplit(url).path)) or "image"
    base = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", base)
    base = re.sub(r"[^\w\-]+", "_", base, flags=re.UNICODE).strip("_")[:40] or "image"
    # хвост из хеша ссылки: две картинки с одинаковым именем не должны подменять друг друга в диалоге
    tail = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
    return f"{base}-{tail}" + (".png" if mime == "image/png" else ".jpg")


def main():
    request = json.loads(sys.stdin.read())
    url = request.get("url")
    if not isinstance(url, str) or not url.strip():
        fail("не указан адрес")
    try:
        final_url, _, content_type, content, clipped = fetch_url.download(url.strip(), MAX_DOWNLOAD)
    except ValueError as error:
        fail(str(error))
    except Exception as error:  # noqa: BLE001
        fail(f"не удалось загрузить: {type(error).__name__}")
    if clipped:
        fail("картинка больше 10 МБ")
    kind = content_type.split(";")[0].strip().lower()
    if kind.startswith("text/") or kind in ("application/json", "application/pdf"):
        fail("по ссылке не картинка (" + kind + "); для страницы используй fetch_url")
    try:
        display, mime, size, vision = normalize(content)
    except ValueError as error:
        fail(str(error))
    except Exception as error:  # noqa: BLE001
        fail(f"не удалось разобрать картинку: {type(error).__name__}")
    json.dump({"url": final_url, "name": file_name(final_url, mime), "mime": mime, "width": size[0], "height": size[1],
               "b64": base64.b64encode(display).decode("ascii"),
               "vision_b64": base64.b64encode(vision).decode("ascii")}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
