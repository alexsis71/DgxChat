"""Извлечение текста из PDF. stdin: байты PDF; stdout: JSON {pages, chars, text, truncated, ocr_pages, ocr_skipped}.

Запускается в контейнере без сети (или локально при --unsafe-local). Разбор PDF — потенциально
опасная операция, поэтому выполняется в песочнице, а не в процессе сервера.

Страницы без текстового слоя (сканы) распознаются tesseract (рус + англ): страница рисуется pdftoppm (poppler).
Если pdftoppm или tesseract недоступны, такие страницы остаются пустыми, как раньше.
"""
import json
import os
import subprocess
import sys
import time

MAX_PAGES = 200
MAX_CHARS = 120_000
# Страница с меньшим числом символов считается сканом
MIN_TEXT_CHARS = 25
OCR_DPI = 200
OCR_MAX_SIDE = 3200  # больше по длинной стороне не рисуем: память и время
# Весь ответ должен уложиться в таймаут маршрута Caddy (65 с), а сервер убивает воркер на 55-й секунде: единый срок для всего
# воркера (считается от запуска процесса), им ограничены и сами pdftoppm и tesseract; накопленное возвращается всегда
OCR_BUDGET_S = 45.0
OCR_PAGE_TIMEOUT_S = 30
MIN_STEP_S = 2.0  # меньше этого на шаг не начинаем: он всё равно не успеет
STARTED = time.monotonic()


def remaining():
    return STARTED + OCR_BUDGET_S - time.monotonic()


def step_timeout():
    """Сколько секунд можно отдать очередному процессу: не больше OCR_PAGE_TIMEOUT_S и не больше остатка общего срока."""
    return min(OCR_PAGE_TIMEOUT_S, remaining())


def ocr_page(pdf_path, number, side_pt, workdir):
    """Текст страницы number (с 1): pdftoppm рисует страницу, tesseract читает.
    None — не вышло; subprocess.TimeoutExpired — не хватило времени (дальше страницы не берём)."""
    dpi = max(72, min(OCR_DPI, int(OCR_MAX_SIDE / (side_pt or 1.0) * 72)))
    prefix = os.path.join(workdir, "page")
    drawn = subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", "-singlefile", "-f", str(number),
                            "-l", str(number), pdf_path, prefix], capture_output=True, timeout=step_timeout())
    if drawn.returncode != 0:
        return None
    if remaining() < MIN_STEP_S:
        raise subprocess.TimeoutExpired("tesseract", 0)
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    done = subprocess.run(["tesseract", prefix + ".png", "stdout", "-l", "rus+eng", "--psm", "3"],
                          capture_output=True, timeout=step_timeout(), env=env)
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace").strip()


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
    # Страницы-сканы определяем заранее, чтобы открыть PyMuPDF только при необходимости
    texts = []
    for page in reader.pages[:MAX_PAGES]:
        texts.append((page.extract_text() or "").strip())
    scans = [i for i, t in enumerate(texts) if len(t) < MIN_TEXT_CHARS]
    ocr_done, ocr_skipped, ocr_marked = 0, 0, set()
    if scans:
        import tempfile

        try:
            with tempfile.TemporaryDirectory() as workdir:
                pdf_path = os.path.join(workdir, "in.pdf")
                with open(pdf_path, "wb") as handle:
                    handle.write(data)
                out_of_time = False
                for i in scans:
                    if out_of_time or remaining() < MIN_STEP_S:
                        ocr_skipped += 1
                        continue
                    try:
                        box = reader.pages[i].mediabox
                        text = ocr_page(pdf_path, i + 1, max(float(box.width), float(box.height)), workdir)
                    except subprocess.TimeoutExpired:
                        # срок вышел посреди страницы: она и остальные остаются нераспознанными, готовое вернём
                        out_of_time = True
                        text = None
                    except Exception:  # noqa: BLE001 — одна плохая страница не должна ронять весь документ
                        text = None
                    if text is None:
                        ocr_skipped += 1
                        continue
                    texts[i] = text
                    ocr_marked.add(i)
                    ocr_done += 1
        except FileNotFoundError:  # нет pdftoppm или tesseract: сканы остаются пустыми, как раньше
            ocr_skipped = len(scans)

    parts, size, truncated, chars = [], 0, total > MAX_PAGES or ocr_skipped > 0, 0
    for number, text in enumerate(texts, start=1):
        chars += len(text)
        mark = ", распознано OCR, возможны ошибки" if number - 1 in ocr_marked else ""
        block = f"[Страница {number}{mark}]\n{text}\n"
        if size + len(block) > MAX_CHARS:
            parts.append(block[: MAX_CHARS - size])
            truncated = True
            break
        parts.append(block)
        size += len(block)
    json.dump({"pages": total, "chars": chars, "text": "\n".join(parts), "truncated": truncated,
               "ocr_pages": ocr_done, "ocr_skipped": ocr_skipped}, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 — отдаём понятную причину серверу
        json.dump({"error": f"{type(e).__name__}: {e}"}, sys.stdout, ensure_ascii=False)
        sys.exit(2)
