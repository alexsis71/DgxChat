# BASE по умолчанию — чистый python. Для обновления без повторной загрузки библиотек (files.pythonhosted.org с DGX
# отдаёт ~35 КБ/с) собирайте поверх готового образа: docker build --build-arg BASE=dgx-sandbox:latest -t dgx-sandbox:latest .
ARG BASE=python:3.12-slim
FROM ${BASE}
# DejaVu — кириллица в создаваемых PDF
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy pandas sympy matplotlib scipy \
    requests beautifulsoup4 lxml pypdf reportlab \
    openpyxl xlsxwriter xlrd python-docx pillow
# Распознавание страниц-сканов при чтении PDF: pdftoppm (poppler) рисует страницу, tesseract (рус + англ) читает.
# Слой стоит после pip намеренно: pip-слой тяжёлый (files.pythonhosted.org с DGX отдаёт ~35 КБ/с), и правка выше
# него заставила бы качать все библиотеки заново.
# jq, zip/unzip, sqlite3, file, bc, ripgrep, patch, curl — для инструмента run_bash (команды над файлами диалога);
# ffmpeg (аудио и видео), pandoc (конвертация документов), qpdf (разбор и склейка PDF);
# chromium + шрифты — снимки публичных веб-страниц (инструмент screenshot_url)
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils \
        tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng jq zip unzip sqlite3 file bc ripgrep patch curl \
        ffmpeg pandoc qpdf \
        chromium fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
COPY worker/ /opt/sandbox/
# Образ только для исполнения кода: сервер песочницы работает на хосте и запускает контейнеры.
# Сборка: docker build -t dgx-sandbox:latest tools/sandbox
