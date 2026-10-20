#!/bin/sh
# Обновляет маршрут /llm/sandbox/* в Caddy на Synology под файлы и чтение страниц:
#   - /run принимает файлы пользователя: лимит тела 128KB -> 12MB (сервер сам ограничивает 8 МБ файлов);
#   - новый маршрут POST /fetch (чтение страницы по ссылке для инструмента fetch_url).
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
import os, sys

src = open(os.environ["CF"], encoding="utf-8").read()
if "@sbx_fetch" in src:
    open(os.environ["OUT"], "w", encoding="utf-8").write(src)
    print("маршрут /fetch уже есть: Caddyfile не меняется")
    sys.exit(0)

RUN_OLD = """	handle @sbx_run {
		request_body {
			max_size 128KB
		}"""
RUN_NEW = """	handle @sbx_run {
		request_body {
			max_size 12MB
		}"""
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
for part in (RUN_OLD, MATCH_OLD, FALLBACK_OLD):
    if src.count(part) != 1:
        sys.exit("не нашёл ровно одно место правки (Caddyfile изменён?):\n" + part)
out = src.replace(RUN_OLD, RUN_NEW, 1).replace(MATCH_OLD, MATCH_NEW, 1)
out = out.replace(FALLBACK_OLD, FETCH + FALLBACK_OLD, 1)
open(os.environ["OUT"], "w", encoding="utf-8").write(out)
print("правки внесены во временную копию")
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
  echo "caddy перезагружен: /llm/sandbox/run принимает файлы (до 12 МБ), добавлен /llm/sandbox/fetch"
else
  echo "reload не удался, возвращаю прежний Caddyfile" >&2
  cp -p "$BACKUP" "$CF"
  exit 1
fi
