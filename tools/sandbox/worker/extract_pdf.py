"""Извлечение текста из PDF. stdin: байты PDF; stdout: JSON {pages, text, truncated}.

Запускается в контейнере без сети (или локально при --unsafe-local). Разбор PDF — потенциально
опасная операция, поэтому выполняется в песочнице, а не в процессе сервера.
"""
import json
import sys

MAX_PAGES = 200
MAX_CHARS = 120_000


def main():
    from pypdf import PdfReader
    import io

    data = sys.stdin.buffer.read()
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise ValueError("PDF защищён паролем")
        except Exception:
            raise ValueError("PDF защищён паролем")
    total = len(reader.pages)
    parts, size, truncated, chars = [], 0, total > MAX_PAGES, 0
    for number, page in enumerate(reader.pages[:MAX_PAGES], start=1):
        text = (page.extract_text() or "").strip()
        chars += len(text)
        block = f"[Страница {number}]\n{text}\n"
        if size + len(block) > MAX_CHARS:
            parts.append(block[: MAX_CHARS - size])
            truncated = True
            break
        parts.append(block)
        size += len(block)
    json.dump({"pages": total, "chars": chars, "text": "\n".join(parts), "truncated": truncated},
              sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 — отдаём понятную причину серверу
        json.dump({"error": f"{type(e).__name__}: {e}"}, sys.stdout, ensure_ascii=False)
        sys.exit(2)
