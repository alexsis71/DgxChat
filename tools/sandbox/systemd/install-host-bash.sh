#!/bin/bash
# Run with sudo from the reviewed checkout. Does not enable or restart the service.
set -euo pipefail
user=${1:?Usage: sudo bash install-host-bash.sh SERVICE_USER}
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || exit 1
id "$user" >/dev/null
source_dir=$(cd -- "$(dirname -- "$0")/.." && pwd)
target=/usr/local/lib/dgx-sandbox
[[ ! -L "$target" ]] || { echo 'Refusing a symlink installation directory' >&2; exit 1; }
install -d -o root -g root -m 755 "$target"
for file in "$source_dir"/*.py; do
    install -o root -g root -m 644 "$file" "$target/"
done
chmod 755 "$target/host_bash.py"
rule=$(mktemp)
trap 'rm -f "$rule"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/local/lib/dgx-sandbox/host_bash.py\n' "$user" > "$rule"
chmod 440 "$rule"
visudo -cf "$rule"
install -o root -g root -m 440 "$rule" /etc/sudoers.d/dgx-sandbox-host-bash
echo 'Host bash helper installed. Enable DGX_SANDBOX_HOST_BASH=1 separately.'
