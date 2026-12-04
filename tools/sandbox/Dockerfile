# BASE по умолчанию — чистый python. Для обновления без повторной загрузки библиотек собирайте поверх готового образа:
# docker build --build-arg BASE=dgx-sandbox:latest -t dgx-sandbox:latest .
ARG BASE=python:3.12-slim
FROM ${BASE}
RUN mkdir -p /work/.tmp && chmod 1777 /work/.tmp
# DejaVu — кириллица в создаваемых PDF
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy pandas sympy matplotlib scipy \
    requests beautifulsoup4 lxml pypdf reportlab \
    openpyxl xlsxwriter xlrd python-docx pillow
# Распознавание страниц-сканов при чтении PDF: pdftoppm (poppler) рисует страницу, tesseract (рус + англ) читает.
# Слой стоит после pip намеренно: pip-слой тяжёлый, и правка выше него заставила бы качать все библиотеки заново.
# jq, zip/unzip, sqlite3, file, bc, ripgrep, patch, curl — для инструмента run_bash (команды над файлами диалога);
# ffmpeg (аудио и видео), pandoc (конвертация документов), qpdf (разбор и склейка PDF);
# git — чтение репозиториев пользователя, смонтированных в /repos только на чтение (--repos-dir);
# chromium + шрифты — снимки публичных веб-страниц (инструмент screenshot_url)
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils \
        tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng jq zip unzip sqlite3 file bc ripgrep patch curl \
        ffmpeg pandoc qpdf git \
        chromium fonts-liberation \
        libreoffice-writer libreoffice-calc libreoffice-impress \
    && rm -rf /var/lib/apt/lists/*
# системный конфиг git: репозитории из /repos принадлежат другому пользователю, хуки не выполняются
RUN printf '[safe]\n\tdirectory = *\n[core]\n\thooksPath = /dev/null\n' > /etc/gitconfig
COPY worker/ /opt/sandbox/
RUN chmod 755 /opt/sandbox/entrypoint.sh && rm -rf /tmp \
    && mkdir -p /work/.tmp && ln -s /work/.tmp /tmp
ENTRYPOINT ["/opt/sandbox/entrypoint.sh"]
# Образ только для исполнения кода: сервер песочницы работает на хосте и запускает контейнеры.
# Сборка: docker build -t dgx-sandbox:latest tools/sandbox
