#!/bin/sh
# Update only DgxChat static files, keeping the Caddy configuration and services intact.
set -eu
[ "$(id -u)" -eq 0 ] || { echo 'Run with sudo' >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
target=/volume1/@appdata/caddy/www-app
[ -d "$target" ] && [ ! -L "$target" ] || { echo 'Unexpected application directory' >&2; exit 1; }
for file in index.html app.js style.css; do
  [ -f "$here/$file" ] || { echo "Missing $file" >&2; exit 1; }
done
backup="$target.bak-$(date +%Y%m%d-%H%M%S)"
cp -a "$target" "$backup"
for file in index.html app.js style.css; do
  install -o sc-caddy -g synocommunity -m 644 "$here/$file" "$target/$file"
done
echo "DgxChat Web files updated; backup: $backup"
