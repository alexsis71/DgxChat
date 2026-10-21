"""Загрузка страницы по ссылке. stdin: JSON {"url": "..."}; stdout: JSON
{url, status, content_type, title, text, truncated} или {"error": "..."}.

Запускается в контейнере с сетью dgx-sandbox-net (LAN, localhost и metadata закрывает setup_network.sh):
сервер песочницы на хосте страницы не скачивает. Дополнительно сами проверяем, что адрес публичный, на каждом
переходе по редиректу. Страница — недоверенные данные: сюда попадает только извлечённый текст.
"""
import io
import ipaddress
import json
import re
import socket
import sys
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 3 * 1024 * 1024
MAX_CHARS = 30_000
MAX_REDIRECTS = 5
MAX_PDF_PAGES = 40
MAX_PAGE_IMAGES = 20
MIN_IMAGE_SIDE = 80
ALLOWED_PORTS = {80, 443, 8080, 8443}
CONNECT_TIMEOUT = 8
READ_TIMEOUT = 15
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; DgxChat/1.0; +personal assistant)",
    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain,application/json;q=0.9,*/*;q=0.5",
    "Accept-Language": "ru,en;q=0.8",
}
DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header", "aside",
             "button", "template"]
BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section", "article",
              "table", "pre", "blockquote", "dt", "dd", "figcaption", "caption"]
CELL_TAGS = ["td", "th"]


def fail(message):
    json.dump({"error": message}, sys.stdout, ensure_ascii=False)
    sys.exit(2)


def check_public(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("допустимы только ссылки http:// и https://")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise ValueError(f"порт {port} не разрешён")
    try:
        infos = socket.getaddrinfo(parts.hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError("адрес не найден")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("адрес не публичный")


def download(url, max_bytes=MAX_BYTES):
    import requests

    session = requests.Session()
    session.max_redirects = MAX_REDIRECTS
    for _ in range(MAX_REDIRECTS + 1):
        check_public(url)
        response = session.get(url, headers=HEADERS, stream=True, allow_redirects=False,
                               timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("Location"):
            url = urljoin(url, response.headers["Location"])
            response.close()
            continue
        break
    else:
        raise ValueError("слишком много переходов")
    if response.status_code >= 400:
        raise ValueError(f"сайт ответил кодом {response.status_code}")
    chunks, size, clipped = [], 0, False
    for chunk in response.iter_content(65536):
        size += len(chunk)
        chunks.append(chunk)
        if size >= max_bytes:
            clipped = True
            break
    response.close()
    return url, response.status_code, response.headers.get("Content-Type", ""), b"".join(chunks), clipped


def tidy(text):
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    out, blank = [], 0
    for line in lines:
        if line:
            blank = 0
            out.append(line)
        else:
            blank += 1
            if blank == 1 and out:
                out.append("")
    return "\n".join(out).strip()


def find_images(soup, base_url):
    """Картинки страницы: og:image и <img> (src, data-src, srcset), без значков, пикселей и data:-ссылок."""
    found, seen = [], set()

    def add(raw, alt, width=None, height=None):
        if not raw or raw.startswith("data:"):
            return
        absolute = urljoin(base_url, raw.strip())
        if not absolute.lower().startswith(("http://", "https://")) or absolute in seen:
            return
        path = urlsplit(absolute).path.lower()
        if path.endswith((".svg", ".ico")):
            return
        # размеры из атрибутов (если есть): значки и счётчики не интересны
        for value in (width, height):
            digits = re.sub(r"\D", "", value or "")
            if digits and int(digits) < MIN_IMAGE_SIDE:
                return
        seen.add(absolute)
        found.append({"url": absolute, "alt": (alt or "").strip()[:160]})

    for meta in soup.find_all("meta", attrs={"property": "og:image"}):
        add(meta.get("content"), "основное изображение страницы")
    for img in soup.find_all("img"):
        raw = img.get("src") or img.get("data-src") or img.get("data-original")
        if not raw and img.get("srcset"):
            raw = img["srcset"].split(",")[0].strip().split(" ")[0]
        add(raw, img.get("alt") or img.get("title"), img.get("width"), img.get("height"))
        if len(found) >= MAX_PAGE_IMAGES:
            break
    return found[:MAX_PAGE_IMAGES]


def html_to_text(content, base_url=""):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content, "lxml")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")[:300]
    images = find_images(soup, base_url) if base_url else []
    for tag in soup(DROP_TAGS):
        tag.decompose()
    # переводы строк — только между блоками: ссылки и выделения внутри абзаца остаются в одной строке
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    for tag in soup.find_all(CELL_TAGS):
        tag.insert_after(" | ")
    body = soup.body or soup
    node = soup.find("article") or soup.find("main") or body
    text = tidy(node.get_text(""))
    # узкий «article» (например, только заголовок) хуже всей страницы
    if node is not body and len(text) < 600:
        whole = tidy(body.get_text(""))
        if len(whole) > len(text):
            text = whole
    return title, text, images


def pdf_to_text(content):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        raise ValueError("PDF защищён паролем")
    parts = []
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        parts.append(f"[Страница {number}]\n{(page.extract_text() or '').strip()}")
    return "", "\n\n".join(parts), []


def main():
    request = json.loads(sys.stdin.read())
    url = request.get("url")
    if not isinstance(url, str) or not url.strip():
        fail("не указан адрес")
    try:
        final_url, status, content_type, content, clipped = download(url.strip())
    except ValueError as error:
        fail(str(error))
    except Exception as error:  # noqa: BLE001 — сетевые ошибки отдаём моделью читаемой строкой
        fail(f"не удалось загрузить: {type(error).__name__}")

    kind = content_type.split(";")[0].strip().lower()
    title = ""
    images = []
    try:
        if kind in ("text/html", "application/xhtml+xml") or (not kind and content[:100].lstrip().startswith(b"<")):
            title, text, images = html_to_text(content, final_url)
        elif kind == "application/pdf" or content[:5] == b"%PDF-":
            title, text, images = pdf_to_text(content)
        elif kind.startswith("text/") or kind in ("application/json", "application/xml", "application/rss+xml",
                                                  "application/atom+xml", "application/javascript"):
            charset = "utf-8"
            match = re.search(r"charset=([\w-]+)", content_type, re.I)
            if match:
                charset = match.group(1)
            try:
                text = tidy(content.decode(charset, errors="replace"))
            except LookupError:
                text = tidy(content.decode("utf-8", errors="replace"))
        else:
            fail(f"тип содержимого не поддерживается: {kind or 'неизвестен'}")
    except ValueError as error:
        fail(str(error))
    except Exception as error:  # noqa: BLE001
        fail(f"не удалось разобрать страницу: {type(error).__name__}")

    truncated = clipped or len(text) > MAX_CHARS
    if not text:
        fail("на странице нет текста (возможно, содержимое подгружается скриптами)")
    json.dump({"url": final_url, "status": status, "content_type": kind, "title": title,
               "text": text[:MAX_CHARS], "chars": len(text), "truncated": truncated, "images": images},
              sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
