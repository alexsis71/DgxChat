FROM python:3.12-slim
# DejaVu — кириллица в создаваемых PDF
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy pandas sympy matplotlib scipy \
    requests beautifulsoup4 lxml pypdf reportlab \
    openpyxl xlsxwriter xlrd python-docx pillow
COPY worker/ /opt/sandbox/
# Образ только для исполнения кода: сервер песочницы работает на хосте и запускает контейнеры.
# Сборка: docker build -t dgx-sandbox:latest tools/sandbox
