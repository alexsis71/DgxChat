#!/bin/sh
# Publish the UI and allow only the model-switch GET and POST through the existing Bearer gate.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
conf=/volume1/@appdata/caddy/Caddyfile
caddy=/var/packages/caddy/target/bin/caddy
if [ "${1:-}" != --check ] && [ "$(id -u)" -ne 0 ]; then
    echo 'Run with sudo' >&2
    exit 1
fi

umask 077
work=$(mktemp -d)
trap 'rm -f "$work/candidate"; rmdir "$work"' EXIT
for file in index.html app.js style.css update-app-files.sh; do
    [ -f "$here/$file" ] || { echo "Missing $file" >&2; exit 1; }
done
curl -fsS --max-time 8 http://10.8.0.10:8033/v1/model-switch |
    python3 -c 'import json,sys; assert {m["id"] for m in json.load(sys.stdin)["models"]} == {"qwen3.8-flash-next", "qwen4-35b-a3b-nvfp4", "hy4-flash", "mistral-small-4", "inkling-2-mini-uncensored-nvfp4"}'
python3 - "$conf" "$work/candidate" <<'PY'
from pathlib import Path
import re
import sys

source, candidate = map(Path, sys.argv[1:])
text = source.read_text()
match = re.search(r'^\(dgx_api\) \{\n.*?^\}', text, re.M | re.S)
if not match:
    raise SystemExit('Missing dgx_api Caddy snippet')
snippet = match.group()
for path in ('/v1/models', '/v1/chat/completions /v1/completions'):
    matcher = r'(?m)^([ \t]+path ' + re.escape(path) + r')(?: /v1/model-switch)?[ \t]*$'
    snippet, count = re.subn(matcher, r'\1 /v1/model-switch', snippet)
    if count != 1:
        raise SystemExit('Unexpected dgx_api path matcher: ' + path)
candidate.write_text(text[:match.start()] + snippet + text[match.end():])
PY
"$caddy" adapt --config "$work/candidate" --adapter caddyfile >/dev/null
if [ "${1:-}" = --check ]; then
    echo 'NAS candidate Caddyfile adapts successfully.'
    exit 0
fi
"$caddy" validate --config "$work/candidate" --adapter caddyfile
backup="$conf.bak-model-switch-$(date +%Y%m%d-%H%M%S)"
cp -p "$conf" "$backup"
cp -p "$conf" "$conf.model-switch-next"
cat "$work/candidate" > "$conf.model-switch-next"
mv -f "$conf.model-switch-next" "$conf"
if "$caddy" reload --config "$conf" --adapter caddyfile && sh "$here/update-app-files.sh"; then
    echo "Model switch published. Caddyfile backup: $backup"
else
    cp -p "$backup" "$conf"
    "$caddy" reload --config "$conf" --adapter caddyfile
    exit 1
fi
