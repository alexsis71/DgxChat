#!/bin/sh
# Устанавливает автозапуск сетевых правил песочницы (юнит dgx-sandbox-network.service).
# Запуск на DGX от root:   sudo sh ~/dgx-sandbox/tools/sandbox/systemd/install-network-autostart.sh
# Удаление:                sudo sh ~/dgx-sandbox/tools/sandbox/systemd/install-network-autostart.sh remove
#
# Что делает: копирует setup_network.sh в /usr/local/sbin/dgx-sandbox-network (root:root, 755), ставит юнит
# в /etc/systemd/system, включает его и сразу применяет правила. Сам интернет для песочницы НЕ включается:
# это отдельный осознанный шаг (drop-in dgx-sandbox-allow-network.conf, см. комментарии в нём).
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPT_SRC="$HERE/../setup_network.sh"
SCRIPT_DST=/usr/local/sbin/dgx-sandbox-network
UNIT=dgx-sandbox-network.service

[ "$(id -u)" -eq 0 ] || { echo "нужен root: sudo sh $0" >&2; exit 1; }

if [ "${1:-}" = "remove" ]; then
  systemctl disable --now "$UNIT" 2>/dev/null || true
  rm -f "/etc/systemd/system/$UNIT" "$SCRIPT_DST"
  systemctl daemon-reload
  # правила и сеть убирает ExecStop при остановке; на случай, если юнит не стоял
  iptables -D DOCKER-USER -i dgxsbx0 -j DGX-SANDBOX 2>/dev/null || true
  iptables -D INPUT -i dgxsbx0 -j DROP 2>/dev/null || true
  iptables -F DGX-SANDBOX 2>/dev/null || true
  iptables -X DGX-SANDBOX 2>/dev/null || true
  docker network rm dgx-sandbox-net 2>/dev/null || true
  echo "автозапуск удалён"
  exit 0
fi

[ -f "$SCRIPT_SRC" ] || { echo "не найден $SCRIPT_SRC" >&2; exit 1; }
# Файлы могли приехать с Windows с окончаниями CRLF: «#!/usr/bin/env bash» не запускается (код 127), поэтому убираем 
tr -d '' < "$SCRIPT_SRC" > "$SCRIPT_DST.new"
chown root:root "$SCRIPT_DST.new"
chmod 755 "$SCRIPT_DST.new"
mv "$SCRIPT_DST.new" "$SCRIPT_DST"
tr -d '' < "$HERE/$UNIT" > "/etc/systemd/system/$UNIT.new"
chown root:root "/etc/systemd/system/$UNIT.new"
chmod 644 "/etc/systemd/system/$UNIT.new"
mv "/etc/systemd/system/$UNIT.new" "/etc/systemd/system/$UNIT"
systemctl daemon-reload
systemctl enable --now "$UNIT"
echo "--- статус юнита:"
systemctl --no-pager --full status "$UNIT" | head -8
echo "--- сеть и правила:"
docker network inspect dgx-sandbox-net --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}}{{end}}'
iptables -S DGX-SANDBOX | head -12
iptables -S DOCKER-USER | head -4
echo "готово: правила применяются при каждой загрузке и перезапуске Docker; интернет для /run по-прежнему выключен"
