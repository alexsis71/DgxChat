#!/bin/sh
# Обновляет маршрут /llm/sandbox/* в Caddy на Synology под файлы и чтение страниц:
#   - /run принимает файлы пользователя: лимит тела до 300MB;
#   - маршрут POST /fetch (чтение страницы по ссылке для инструмента fetch_url) добавляется, если его ещё нет.
#   - маршрут POST /image (картинка со страницы для инструмента show_image) добавляется, если его ещё нет;
#   - маршрут PUT /files/<sha256> (загрузка файла в кэш песочницы; тело до 110MB) добавляется, если его ещё нет;
#   - маршрут POST /screenshot (снимок публичной страницы для инструмента screenshot_url) добавляется, если его ещё нет;
#   - ожидание ответа /run поднимается с 35 до 85 с (запуск по просьбе модели может идти до 60 с);
#   - маршрут /shared/* (общие чаты на DGX, вкладка «Общие» приложения) добавляется, если его ещё нет.
#   - GET/POST /dgx/status и /services/images* для прямых запросов Delphi добавляются отдельно.
# Запуск на NAS от root:   sudo sh ~/caddy-bundle/caddy-update-files-route.sh
# Проверка без root и без изменений:   DRY_RUN=1 sh ~/caddy-bundle/caddy-update-files-route.sh
# Делает резервную копию Caddyfile, проверяет новый конфиг (caddy validate) и только потом делает reload;
# при ошибке прежний Caddyfile возвращается. Повторный запуск безопасен.
set -eu

CF=${CF:-/volume1/@appdata/caddy/Caddyfile}
CADDY=${CADDY:-/var/packages/caddy/target/bin/caddy}
OWNER=sc-caddy:synocommunity
DRY_RUN=${DRY_RUN:-0}

if [ "$DRY_RUN" != 1 ] && [ "$(id -u)" -ne 0 ]; then
  echo "нужен root: sudo sh $0" >&2
  exit 1
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

CF="$CF" OUT="$WORK/Caddyfile.new" python3 - <<'PY'
import os, re, sys

src = open(os.environ["CF"], encoding="utf-8").read()
out = src

# 2. маршрут /fetch
if "@sbx_fetch" not in out:
    MATCH_OLD = """	@sbx_pdf_create {
		method POST
		path /pdf/create
	}
"""
    MATCH_NEW = MATCH_OLD + """	@sbx_fetch {
		method POST
		path /fetch
	}
"""
    FALLBACK_OLD = """	handle {
		respond "Not found" 404
	}
}

ds888.dscloud.me:8002 {"""
    FETCH = """	handle @sbx_fetch {
		request_body {
			max_size 8KB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 40s
			}
		}
	}
"""
    for part in (MATCH_OLD, FALLBACK_OLD):
        if out.count(part) != 1:
            sys.exit("не нашёл ровно одно место правки (Caddyfile изменён?):\n" + part)
    out = out.replace(MATCH_OLD, MATCH_NEW, 1).replace(FALLBACK_OLD, FETCH + FALLBACK_OLD, 1)

# 3. маршрут /image (картинка со страницы для инструмента show_image)
if "@sbx_image" not in out:
    FETCH_MATCH = """	@sbx_fetch {
		method POST
		path /fetch
	}
"""
    IMAGE_MATCH = FETCH_MATCH + """	@sbx_image {
		method POST
		path /image
	}
"""
    FALLBACK = """	handle {
		respond "Not found" 404
	}
}

ds888.dscloud.me:8002 {"""
    IMAGE = """	handle @sbx_image {
		request_body {
			max_size 8KB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 60s
			}
		}
	}
"""
    for part in (FETCH_MATCH, FALLBACK):
        if out.count(part) != 1:
            sys.exit("не нашёл ровно одно место правки для /image (Caddyfile изменён?):\n" + part)
    out = out.replace(FETCH_MATCH, IMAGE_MATCH, 1).replace(FALLBACK, IMAGE + FALLBACK, 1)

# 4. маршрут PUT /files/* (кэш файлов песочницы: файл загружается один раз, дальше запуски ссылаются на хеш)
if "@sbx_files" not in out:
    IMAGE_MATCH2 = """	@sbx_image {
		method POST
		path /image
	}
"""
    FILES_MATCH = IMAGE_MATCH2 + """	@sbx_files {
		method PUT
		path_regexp ^/files/[0-9a-f]{64}$
	}
"""
    FALLBACK2 = """	handle {
		respond "Not found" 404
	}
}

ds888.dscloud.me:8002 {"""
    FILES = """	handle @sbx_files {
		request_body {
			max_size 32MB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 300s
			}
		}
	}
"""
    for part in (IMAGE_MATCH2, FALLBACK2):
        if out.count(part) != 1:
            sys.exit("не нашёл ровно одно место правки для /files (Caddyfile изменён?):\n" + part)
    out = out.replace(IMAGE_MATCH2, FILES_MATCH, 1).replace(FALLBACK2, FILES + FALLBACK2, 1)

# 5. маршрут /screenshot (снимок публичной страницы для инструмента screenshot_url; Chromium до 40 с, весь ответ до 55 с)
if "@sbx_screenshot" not in out:
    FILES_ANCHOR = """	@sbx_files {
		method PUT
		path_regexp ^/files/[0-9a-f]{64}$
	}
"""
    FALLBACK3 = """	handle {
		respond "Not found" 404
	}
}

ds888.dscloud.me:8002 {"""
    SHOT = """	handle @sbx_screenshot {
		request_body {
			max_size 8KB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 70s
			}
		}
	}
"""
    for part in (FILES_ANCHOR, FALLBACK3):
        if out.count(part) != 1:
            sys.exit("не нашёл ровно одно место правки для /screenshot (Caddyfile изменён?):\n" + part)
    out = out.replace(FILES_ANCHOR, FILES_ANCHOR + """	@sbx_screenshot {
		method POST
		path /screenshot
	}
""", 1).replace(FALLBACK3, SHOT + FALLBACK3, 1)

# 7. маршрут /shared/* (общие чаты на DGX: вкладка «Общие» приложения; любой метод, тело до 100 МБ: сообщение с картинками и файлы чата)
if "@sbx_shared" not in out:
    SCREENSHOT_ANCHOR = """	@sbx_screenshot {
		method POST
		path /screenshot
	}
"""
    FALLBACK4 = """	handle {
		respond "Not found" 404
	}
}

ds888.dscloud.me:8002 {"""
    SHARED = """	handle @sbx_shared {
		request_body {
			max_size 100MB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 120s
			}
		}
	}
"""
    for part in (SCREENSHOT_ANCHOR, FALLBACK4):
        if out.count(part) != 1:
            sys.exit("не нашёл ровно одно место правки для /shared (Caddyfile изменён?):\n" + part)
    out = out.replace(SCREENSHOT_ANCHOR, SCREENSHOT_ANCHOR + """	@sbx_shared path /shared/*
""", 1).replace(FALLBACK4, SHARED + FALLBACK4, 1)

# Web вызывает эти операции внутри оркестратора, Delphi обращается через Caddy.
# Внешняя Bearer-проверка остаётся общей для всего snippet.
if "@sbx_control" not in out:
    anchor = "(dgx_sandbox) {"
    if out.count(anchor) != 1:
        sys.exit("не нашёл ровно один snippet dgx_sandbox")
    control = """
	@sbx_control {
		method GET POST
		path /dgx/status /services/images /services/images/*
	}
	handle @sbx_control {
		request_body {
			max_size 32MB
		}
		reverse_proxy 10.8.0.10:8020 {
			header_up Authorization "Bearer {file./var/packages/caddy/var/secrets/dgx-sandbox-token}"
			transport http {
				dial_timeout 5s
				response_header_timeout 45s
			}
		}
	}
"""
    out = out.replace(anchor, anchor + control, 1)

# 6. /run ждёт ответ дольше 35 с: модель может попросить до 60 с на запуск (поле timeout), плюс до 10 с ожидания сессии и запуск
# контейнера; клиент ждёт 90 с
start = out.find("handle @sbx_run {")
if start >= 0:
    end = out.find("handle @", start + 10)
    block = out[start:end if end > 0 else len(out)]
    if "response_header_timeout 35s" in block:
        out = out[:start] + block.replace("response_header_timeout 35s", "response_header_timeout 85s", 1) + (out[end:] if end > 0 else "")

# Применяем лимиты и к уже существующим блокам.
for handler, size in (("sbx_run", "300MB"), ("sbx_files", "110MB"),
                      ("sbx_pdf_extract", "24MB"), ("sbx_shared", "110MB")):
    pattern = re.compile(r"(handle @" + handler + r" \{\s*request_body \{\s*max_size )\S+")
    out, count = pattern.subn(lambda match: match[1] + size, out)
    if count != 1:
        sys.exit("не нашёл ровно один блок handle @" + handler)

open(os.environ["OUT"], "w", encoding="utf-8").write(out)
print("изменений нет" if out == src else "правки внесены во временную копию")
PY

if cmp -s "$CF" "$WORK/Caddyfile.new"; then
  echo "готово: изменений нет"
  exit 0
fi

if [ "$DRY_RUN" = 1 ]; then
  "$CADDY" adapt --config "$WORK/Caddyfile.new" --adapter caddyfile > /dev/null
  echo "DRY_RUN: синтаксис верный (caddy adapt); изменения:"
  diff -u "$CF" "$WORK/Caddyfile.new" || true
  exit 0
fi

"$CADDY" validate --config "$WORK/Caddyfile.new" --adapter caddyfile > "$WORK/validate.log" 2>&1 || {
  echo "новый конфиг не проходит проверку, ничего не изменено:" >&2
  tail -20 "$WORK/validate.log" >&2
  exit 1
}

BACKUP="$CF.bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$CF" "$BACKUP"
cp "$WORK/Caddyfile.new" "$CF"
chown "$OWNER" "$CF"
chmod 644 "$CF"
echo "бэкап: $BACKUP"

if "$CADDY" reload --config "$CF" --adapter caddyfile; then
  echo "caddy перезагружен: маршруты песочницы, /dgx/status и /services/images доступны"
else
  echo "reload не удался, возвращаю прежний Caddyfile" >&2
  cp -p "$BACKUP" "$CF"
  exit 1
fi
