"""Regression check for title/blockquote rendering. Requires reportlab and pypdf; no server or Docker.

python tests/check_pdf_renderer.py [--output path/to/preview.pdf]
"""
import argparse
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("render_pdf", ROOT / "tools/sandbox/worker/render_pdf.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
original_find_font = worker.find_font


def test_font(name, fallback=None):
    # Windows test host uses installed Cyrillic fonts; production Linux keeps DejaVu.
    if os.name == "nt":
        names = {"DejaVuSans.ttf": "arial.ttf", "DejaVuSans-Bold.ttf": "arialbd.ttf",
                 "DejaVuSans-Oblique.ttf": "ariali.ttf", "DejaVuSans-BoldOblique.ttf": "arialbi.ttf",
                 "DejaVuSansMono.ttf": "consola.ttf"}
        return str(Path(os.environ["WINDIR"]) / "Fonts" / names[name])
    return original_find_font(name, fallback)


def render(content):
    output = io.StringIO()
    with patch.object(worker, "find_font", test_font), patch("sys.stdin", io.StringIO(json.dumps({
            "title": "Проверка PDF", "content": content}))), patch("sys.stdout", output):
        worker.main()
    result = json.loads(output.getvalue())
    pdf = base64.b64decode(result["pdf_base64"])
    reader = PdfReader(io.BytesIO(pdf))
    return pdf, "\n".join(p.extract_text() for p in reader.pages), result["pages"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    content = ("\n# Проверка PDF\n\nОбычный абзац.\n> **Важно:** данные вымышленные.\n"
               "> Это вторая строка цитаты.\n>\n> Продолжение.\n\n## Смета\n\n"
               "| Показатель | Значение |\n| --- | --- |\n| Итого | 101 200 руб. |\n"
               "| Прибыль | 6 800 руб. |\n\n- Первый пункт\n- Второй пункт\n")
    pdf, text, pages = render(content)
    assert text.count("Проверка PDF") == 1, text
    assert ">" not in text and "Это вторая строка цитаты." in text and "Продолжение." in text, text
    assert "101 200 руб." in text and "6 800 руб." in text and pages == 1, text
    _, text, _ = render("# Другая тема\n\nТекст.")
    assert "Другая тема" in text, text
    _, text, _ = render("```\n> literal code\n```\n")
    assert "> literal code" in text, text
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(pdf)
    print("ok: PDF title, quotes, Cyrillic, table, distinct heading, literal code")


if __name__ == "__main__":
    main()
