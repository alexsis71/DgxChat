#!/bin/sh
set -eu
conf=/volume1/@appdata/caddy/Caddyfile
caddy=/var/packages/caddy/target/bin/caddy
mode=${1:-apply}
[ "$mode" = apply ] || [ "$mode" = --check ] || exit 2
if [ "$mode" = apply ] && [ "$(id -u)" -ne 0 ]; then
    echo 'Run with sudo' >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -f "$work/candidate"; rmdir "$work"' EXIT
umask 077
curl -fsS --connect-timeout 4 --max-time 8 http://10.8.0.10:8033/v1/models |
    python3 -c 'import json,sys; assert {"qwen3.8-flash-next", "mistral-small-4"} <= {m["id"] for m in json.load(sys.stdin)["data"]}'
python3 - "$conf" "$work/candidate" <<'PY'
from pathlib import Path
import re
import sys

source, target = map(Path, sys.argv[1:])
text = source.read_text()
match = re.search(r'^\(dgx_api\) \{\n.*?^\}', text, re.M | re.S)
assert match is not None
snippet = match.group()
old = 'reverse_proxy 10.8.0.10:8002 {'
new = 'reverse_proxy 10.8.0.10:8033 {'
if snippet.count(new) == 2 and old not in snippet:
    target.write_text(text)
else:
    assert snippet.count(old) == 2 and new not in snippet, 'Unexpected dgx_api upstreams'
    changed = snippet.replace(old, new).replace('response_header_timeout 300s', 'response_header_timeout 600s')
    target.write_text(text[:match.start()] + changed + text[match.end():])
PY
"$caddy" adapt --config "$work/candidate" --adapter caddyfile >/dev/null
if [ "$mode" = --check ]; then
    echo 'NAS candidate Caddyfile adapts successfully and DGX ingress is reachable.'
    exit 0
fi
"$caddy" validate --config "$work/candidate" --adapter caddyfile
backup="$conf.bak-llama-swap-$(date +%Y%m%d-%H%M%S)"
cp -p "$conf" "$backup"
cp -p "$conf" "$conf.llama-swap-next"
cat "$work/candidate" > "$conf.llama-swap-next"
mv -f "$conf.llama-swap-next" "$conf"
if "$caddy" reload --config "$conf" --adapter caddyfile; then
    echo "llama-swap route installed. Backup: $backup"
else
    cp -p "$backup" "$conf"
    "$caddy" reload --config "$conf" --adapter caddyfile
    exit 1
fi
