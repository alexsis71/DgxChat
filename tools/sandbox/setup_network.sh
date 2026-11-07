#!/usr/bin/env bash
# Создаёт docker-сеть dgx-sandbox-net для песочницы с интернетом и закрывает из неё LAN/localhost.
# Нужен root. Идемпотентен. Правила iptables не переживают перезагрузку: запускайте при старте
# (systemd oneshot / rc.local) перед sandbox_server.py --allow-network.
#   sudo ./setup_network.sh          создать/обновить
#   sudo ./setup_network.sh remove   удалить сеть и правила
set -euo pipefail

NET=dgx-sandbox-net
BRIDGE=dgxsbx0
SUBNET=172.30.99.0/24
CHAIN=DGX-SANDBOX
# Всё, что не должно быть доступно коду модели: LAN, loopback, link-local/metadata, CGNAT (Tailscale и т.п.)
BLOCKED=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8 169.254.0.0/16 100.64.0.0/10 224.0.0.0/4)

[ "$(id -u)" -eq 0 ] || { echo "нужен root" >&2; exit 1; }

if [ "${1:-}" = "pip" ]; then
  helper="$(dirname "$0")/setup_pip_network.py"
  [ -f "$helper" ] || helper=/usr/local/lib/dgx-sandbox/setup_pip_network.py
  exec /usr/bin/python3 "$helper"
fi

cleanup_rules() {
  iptables -D DOCKER-USER -i "$BRIDGE" -j "$CHAIN" 2>/dev/null || true
  iptables -D INPUT -i "$BRIDGE" -j DROP 2>/dev/null || true
  iptables -F "$CHAIN" 2>/dev/null || true
  iptables -X "$CHAIN" 2>/dev/null || true
}

if [ "${1:-}" = "remove" ]; then
  cleanup_rules
  docker network rm "$NET" 2>/dev/null || true
  echo "удалено"; exit 0
fi

docker network inspect "$NET" >/dev/null 2>&1 || docker network create \
  --driver bridge --subnet "$SUBNET" \
  -o com.docker.network.bridge.name="$BRIDGE" \
  -o com.docker.network.bridge.enable_icc=false "$NET" >/dev/null

cleanup_rules
iptables -N "$CHAIN"
# не более 100 одновременных соединений с одного контейнера (защита от сканирования и флуда)
iptables -A "$CHAIN" -p tcp -m connlimit --connlimit-above 100 -j DROP
for net in "${BLOCKED[@]}"; do
  iptables -A "$CHAIN" -d "$net" -j DROP
done
iptables -A "$CHAIN" -j RETURN
# DOCKER-USER проверяется раньше правил Docker
iptables -I DOCKER-USER 1 -i "$BRIDGE" -j "$CHAIN"
# трафик к самому хосту (шлюз сети) идёт через INPUT, не через FORWARD
iptables -I INPUT 1 -i "$BRIDGE" -j DROP

# IPv6 в сети не включён; на всякий случай закрываем и его
if command -v ip6tables >/dev/null; then
  ip6tables -C FORWARD -i "$BRIDGE" -j DROP 2>/dev/null || ip6tables -I FORWARD 1 -i "$BRIDGE" -j DROP
fi
echo "сеть $NET готова ($SUBNET, мост $BRIDGE); LAN и localhost закрыты"
