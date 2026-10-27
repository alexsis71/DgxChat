#!/bin/sh
# Копирует skills/*.md на DGX в каталог скиллов сервера песочницы (существующие с тем же именем заменяются).
# Использование: sh tools/install-skills.sh [ssh-алиас]   (по умолчанию dgx-sl)
set -e
host="${1:-dgx-sl}"
dir=".local/share/dgx-sandbox/shared/skills"
cd "$(dirname "$0")/.."
ssh "$host" "mkdir -p ~/$dir"
scp skills/*.md "$host:$dir/"
ssh "$host" "ls ~/$dir"
