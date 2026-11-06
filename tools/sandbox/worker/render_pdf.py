"""Создание PDF из простого markdown. stdin: JSON {title, content}; stdout: JSON {pdf_base64, pages}.

Поддерживается: # / ## / ### заголовки, абзацы, списки (-, *, 1.), блоки ``` кода, таблицы |a|b|,
горизонтальная линия ---, **жирный** и *курсив* внутри строки. Шрифт DejaVu — для кириллицы.
"""
import base64
import io
import json
import re
import sys
from xml.sax.saxutils import escape

FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu"]
MAX_CONTENT = 200_000


def find_font(name, fallback=None):
    """DejaVuSans-Oblique есть только в fonts-dejavu-extra: без него курсив рисуется прямым шрифтом."""
    import os
    for wanted in (name, fallback):
        for d in FONT_DIRS:
            path = os.path.join(d, wanted or "")
            if wanted and os.path.exists(path):
                return path
    raise FileNotFoundError(f"шрифт {name} не найден (установите fonts-dejavu-core)")


def inline(text):
    text = escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"`(.+?)`", r'<font face="Mono">\1</font>', text)
    return text


def main():
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (HRFlowable, ListFlowable, ListItem, Paragraph, Preformatted,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)

    payload = json.loads(sys.stdin.read())
    title = str(payload.get("title") or "Документ")[:200]
    content = str(payload.get("content") or "")[:MAX_CONTENT]

    pdfmetrics.registerFont(TTFont("Sans", find_font("DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("Sans-Bold", find_font("DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("Sans-Italic", find_font("DejaVuSans-Oblique.ttf", "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("Sans-BoldItalic", find_font("DejaVuSans-BoldOblique.ttf", "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("Mono", find_font("DejaVuSansMono.ttf")))
    pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans-Italic",
                                  boldItalic="Sans-BoldItalic")

    body = ParagraphStyle("body", fontName="Sans", fontSize=10.5, leading=15, spaceAfter=6)
    heads = {n: ParagraphStyle(f"h{n}", fontName="Sans-Bold", fontSize=size, leading=size + 5,
                               spaceBefore=10, spaceAfter=6)
             for n, size in ((1, 20), (2, 15), (3, 12.5))}
    code = ParagraphStyle("code", fontName="Mono", fontSize=8.5, leading=11, backColor=colors.whitesmoke,
                          borderPadding=4, spaceAfter=8)
    cell = ParagraphStyle("cell", fontName="Sans", fontSize=9, leading=12)
    quote = ParagraphStyle("quote", parent=body, leftIndent=12, textColor=colors.darkslategrey)

    story = [Paragraph(inline(title), heads[1])]
    lines = content.splitlines()
    # title уже напечатан выше; модель часто повторяет его первым Markdown-заголовком.
    first = next((n for n, line in enumerate(lines) if line.strip()), None)
    if first is not None:
        heading = re.fullmatch(r"\s*#{1,3}\s+(.+?)\s*", lines[first])
        if heading and inline(heading.group(1)) == inline(title):
            lines.pop(first)
    i = 0

    def flush_list(items, ordered):
        if items:
            story.append(ListFlowable([ListItem(Paragraph(inline(t), body)) for t in items],
                                      bulletType="1" if ordered else "bullet",
                                      bulletFontName="Sans", leftIndent=14))

    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("```"):
            i += 1
            block = []
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            story.append(Preformatted("\n".join(block), code))
        elif re.fullmatch(r"-{3,}|\*{3,}", line.strip()):
            story.append(HRFlowable(width="100%", color=colors.lightgrey))
        elif re.match(r"\s*>\s?", line):
            block = []
            while i < len(lines) and re.match(r"\s*>\s?", lines[i]):
                block.append(re.sub(r"^\s*>\s?", "", lines[i]).strip())
                i += 1
            story.append(Paragraph(inline(" ".join(block)), quote))
            continue
        elif (m := re.match(r"(#{1,3})\s+(.*)", line)):
            story.append(Paragraph(inline(m.group(2)), heads[len(m.group(1))]))
        elif re.match(r"\s*([-*]|\d+[.)])\s+", line):
            ordered = bool(re.match(r"\s*\d+[.)]\s+", line))
            items = []
            while i < len(lines) and re.match(r"\s*([-*]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+[.)])\s+", "", lines[i]))
                i += 1
            flush_list(items, ordered)
            continue
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append([Paragraph(inline(c), cell) for c in cells])
                i += 1
            if rows:
                table = Table(rows, repeatRows=1)
                table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                                           ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
                story += [table, Spacer(1, 8)]
            continue
        elif line.strip():
            para = [line.strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(
                    r"(#{1,3}\s|```|\||\s*>|\s*([-*]|\d+[.)])\s)", lines[i]):
                para.append(lines[i].strip())
                i += 1
            story.append(Paragraph(inline(" ".join(para)), body))
            continue
        i += 1

    buffer = io.BytesIO()
    pages = {"n": 0}

    def footer(canvas, doc):
        pages["n"] = doc.page
        canvas.setFont("Sans", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawCentredString(A4[0] / 2, 10 * mm, str(doc.page))

    doc = SimpleDocTemplate(buffer, pagesize=A4, title=title, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    json.dump({"pdf_base64": base64.b64encode(buffer.getvalue()).decode("ascii"), "pages": pages["n"]},
              sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        json.dump({"error": f"{type(e).__name__}: {e}"}, sys.stdout, ensure_ascii=False)
        sys.exit(2)
