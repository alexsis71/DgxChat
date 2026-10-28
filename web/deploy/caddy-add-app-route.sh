#!/bin/sh
# Публикует веб-пилот DgxChat на Synology: https://ds888.dscloud.me:8002/app/
#   - кладёт index.html, style.css, app.js в /var/packages/caddy/var/www-app (рядом лежит старый веб-чат в www, его это не касается);
#   - добавляет в Caddyfile маршрут /app/* (статика без пароля: на странице нет данных, а API /llm/sandbox/* требует ключ чата,
#     который вводится в настройках страницы) со своим заголовком CSP, где разрешены data: и blob: для картинок
#     (общий заголовок /llm/* их запрещает, поэтому страница живёт вне /llm);
#   - перед правкой делает резервную копию Caddyfile, проверяет новый конфиг (caddy validate) и только потом делает reload;
#     при ошибке прежний Caddyfile возвращается. Повторный запуск безопасен: файлы обновляются, маршрут не дублируется.
#
# Запуск на NAS от root (папка со скриптом должна содержать index.html, style.css и app.js):
#   sudo sh ~/caddy-bundle/web-app/caddy-add-app-route.sh
# Проверка без root и без изменений (покажет diff Caddyfile):
#   DRY_RUN=1 sh ~/caddy-bundle/web-app/caddy-add-app-route.sh
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-$HERE}
CF=${CF:-/volume1/@appdata/caddy/Caddyfile}
CADDY=${CADDY:-/var/packages/caddy/target/bin/caddy}
APPDIR=${APPDIR:-/volume1/@appdata/caddy/www-app}
OWNER=sc-caddy:synocommunity
DRY_RUN=${DRY_RUN:-0}
FILES="index.html style.css app.js"

if [ "$DRY_RUN" != 1 ] && [ "$(id -u)" -ne 0 ]; then
  echo "нужен root: sudo sh $0" >&2
  exit 1
fi
for f in $FILES; do
  [ -f "$SRC/$f" ] || { echo "нет файла $SRC/$f" >&2; exit 1; }
done

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

CF="$CF" OUT="$WORK/Caddyfile.new" APPDIR="$APPDIR" python3 - <<'PY'
import os, sys

src = open(os.environ["CF"], encoding="utf-8").read()
out = src

if "handle_path /app/*" not in out:
    anchor = "\t# Остальные пути на этом порту не обслуживаются"
    if out.count(anchor) != 1:
        sys.exit("не нашёл ровно одно место правки (комментарий перед последним handle в блоке ds888.dscloud.me:8002); Caddyfile изменён?")
    block = """\t# Веб-пилот DgxChat (статика): https://ds888.dscloud.me:8002/app/
\t# Без пароля: на странице нет данных, API (/llm/sandbox/*) требует ключ чата. Свой CSP: картинки страницы идут из data: и blob:.
\tredir /app /app/ 308
\thandle_path /app/* {
\t\theader Cache-Control "no-store"
\t\theader X-Content-Type-Options "nosniff"
\t\theader Referrer-Policy "no-referrer"
\t\theader Content-Security-Policy "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
\t\troot * %s
\t\tfile_server
\t}

""" % os.environ["APPDIR"].replace("/volume1/@appdata/caddy", "/var/packages/caddy/var")
    out = out.replace(anchor, block + anchor, 1)

open(os.environ["OUT"], "w", encoding="utf-8").write(out)
print("изменений в Caddyfile нет" if out == src else "правки внесены во временную копию")
PY

if [ "$DRY_RUN" = 1 ]; then
  "$CADDY" adapt --config "$WORK/Caddyfile.new" --adapter caddyfile > /dev/null
  echo "DRY_RUN: синтаксис верный (caddy adapt); файлы в $APPDIR не копируются; изменения Caddyfile:"
  diff -u "$CF" "$WORK/Caddyfile.new" || true
  exit 0
fi

# файлы страницы: до правки конфига, чтобы после reload маршрут сразу отдавал страницу
mkdir -p "$APPDIR"
for f in $FILES; do
  cp "$SRC/$f" "$APPDIR/$f"
done
chown -R "$OWNER" "$APPDIR"
chmod 755 "$APPDIR"
chmod 644 "$APPDIR"/*
echo "файлы страницы: $APPDIR"

if cmp -s "$CF" "$WORK/Caddyfile.new"; then
  echo "готово: маршрут /app уже есть, файлы обновлены"
  exit 0
fi

"$CADDY" validate --config "$WORK/Caddyfile.new" --adapter caddyfile > "$WORK/validate.log" 2>&1 || {
  echo "новый конфиг не проходит проверку, Caddyfile не изменён:" >&2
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
  echo "caddy перезагружен: страница https://ds888.dscloud.me:8002/app/"
else
  echo "reload не удался, возвращаю прежний Caddyfile" >&2
  cp -p "$BACKUP" "$CF"
  exit 1
fi
