#!/bin/sh
# Run on DGX with sudo. Does not enable package installation in the application.
set -eu
[ "$(id -u)" -eq 0 ] || { echo 'Root is required' >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
install -d -o root -g root -m 755 /usr/local/lib/dgx-sandbox
install -o root -g root -m 644 "$here/../setup_pip_network.py" /usr/local/lib/dgx-sandbox/setup_pip_network.py
install -o root -g root -m 755 "$here/../setup_network.sh" /usr/local/sbin/dgx-sandbox-network
for unit in dgx-sandbox-pip-network.service dgx-sandbox-pip-refresh.service dgx-sandbox-pip-refresh.timer; do
  install -o root -g root -m 644 "$here/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now dgx-sandbox-pip-network.service dgx-sandbox-pip-refresh.timer
echo 'PyPI-only network installed. Enable the user-service pip drop-in separately.'
